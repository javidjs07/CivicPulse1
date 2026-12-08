"""Validation: one test per rule, row accounting, deduplication, Pandera contract."""

from __future__ import annotations

import pandas as pd
import pandera.pandas as pa
import pytest

from civicpulse.ingestion.loader import SourceFile, read_source_file
from civicpulse.validation.checks import (
    AccountingError,
    build_loaded_schema,
    locality_key,
    normalise_zone,
    parse_datetimes,
    run_checks,
)
from tests.conftest import SYNTHETIC_PII, make_row, rid, write_month


@pytest.fixture
def sample(settings, sample_source):
    return run_checks(read_source_file(sample_source, settings), settings)


def check_rows(settings, rows, month="2026-03", **kwargs):
    path = write_month(settings.input_dir, month, rows, **kwargs)
    return run_checks(read_source_file(SourceFile(path, month), settings), settings)


def codes_for(result, row_number, month="2026-03"):
    issues = result.issues
    return set(issues[issues["row_id"] == rid(row_number, month)]["reason_code"])


# ------------------------------------------------------------------ row accounting
def test_row_accounting_on_sample(sample):
    assert sample.rows_read == 24
    assert sample.rows_loaded == 12 and sample.rows_set_aside == 12
    assert sample.accounting_ok
    loaded_ids, aside_ids = set(sample.loaded["row_id"]), set(sample.quarantine["row_id"])
    assert not loaded_ids & aside_ids
    assert loaded_ids | aside_ids == {rid(n) for n in range(1, 25)}  # every row has a disposition


def test_accounting_error_is_raised_when_a_row_is_lost(settings, monkeypatch):
    raw = read_source_file(
        SourceFile(write_month(settings.input_dir, "2026-03", [make_row(1)]), "2026-03"), settings
    )
    raw.rows_read = 5  # simulate a loader bug
    with pytest.raises(AccountingError):
        run_checks(raw, settings)


def test_whole_file_rejection_quarantines_every_row(settings):
    header = ["COMP_NO", "REG_DT"]
    result = check_rows(settings, [make_row(i) for i in range(1, 4)], header=header)
    assert result.rows_read == 3 and result.rows_set_aside == 3 and result.rows_loaded == 0
    assert set(result.quarantine["reason_codes"]) == {"INVALID_RECORD_STRUCTURE"}
    assert result.accounting_ok and result.file_warnings


# ------------------------------------------------------------------ each set-aside rule
def test_invalid_date_format(sample):
    assert "INVALID_DATE_FORMAT" in codes_for(sample, 10)


def test_missing_required_value(sample):
    assert "MISSING_REQUIRED_VALUE" in codes_for(sample, 14)  # blank REG_DT
    assert "MISSING_REQUIRED_VALUE" in codes_for(sample, 15)  # CLOSED without CLOSE_DT


@pytest.mark.parametrize("column", ["COMP_NO", "REG_DT", "COMP_TYPE", "STATUS", "SOURCE"])
def test_each_required_column_is_enforced(settings, column):
    result = check_rows(settings, [make_row(1, **{column: ""})])
    assert result.rows_set_aside == 1
    assert "MISSING_REQUIRED_VALUE" in result.quarantine.loc[0, "reason_codes"]


def test_close_before_registered(sample):
    assert "CLOSE_BEFORE_REGISTERED" in codes_for(sample, 9)


def test_close_equal_to_registered_is_allowed(settings):
    result = check_rows(settings, [make_row(1, CLOSE_DT="10-03-2026 09:00")])
    assert result.rows_loaded == 1


def test_unknown_category(sample):
    assert "UNKNOWN_COMPLAINT_CATEGORY" in codes_for(sample, 11)


def test_unknown_zone_but_blank_zone_is_not_an_error(sample):
    assert "UNKNOWN_ZONE" in codes_for(sample, 12)
    assert "UNKNOWN_ZONE" not in codes_for(sample, 4)


def test_invalid_status(sample):
    assert "INVALID_STATUS" in codes_for(sample, 13)


def test_unknown_source_channel(sample):
    assert "UNKNOWN_SOURCE" in codes_for(sample, 19)


def test_malformed_comp_no_and_wrong_field_count(sample):
    assert "INVALID_RECORD_STRUCTURE" in codes_for(sample, 20)
    assert "INVALID_RECORD_STRUCTURE" in codes_for(sample, 21)
    assert (
        sample.quarantine.set_index("row_id")
        .loc[rid(21), "reason_details"]
        .startswith("row has 12 fields")
    )


def test_set_aside_rows_carry_reason_codes_and_traceability(sample):
    q = sample.quarantine
    assert q["reason_codes"].notna().all() and (q["reason_codes"] != "").all()
    assert q["file_sha256"].nunique() == 1 and (q["source_file"] == "sample_complaints.csv").all()


# ------------------------------------------------------------------ documented corrections
def test_corrections_are_documented_not_silent(sample):
    row = sample.loaded.set_index("row_id").loc[rid(2)]
    assert row["disposition"] == "LOADED_CORRECTED"
    assert set(row["corrections"].split(";")) == {
        "CATEGORY_VARIANT_MAPPED",
        "ZONE_FORMAT_NORMALISED",
        "CASE_NORMALISED",
    }
    assert (row["category_raw"], row["category_key"]) == (
        "Leakage - Main Line",
        "LEAKAGE",
    )  # raw kept
    assert (row["zone_raw"], row["zone_key"], row["status"]) == ("Z-04", "ZONE 4", "OPEN")
    assert codes_for(sample, 2) >= {
        "CATEGORY_VARIANT_MAPPED",
        "ZONE_FORMAT_NORMALISED",
        "CASE_NORMALISED",
    }


def test_clean_row_has_no_corrections(sample):
    row = sample.loaded.set_index("row_id").loc[rid(1)]
    assert row["disposition"] == "LOADED" and row["corrections"] == ""


def test_blank_zone_becomes_unallocated_and_row_is_kept(sample):
    row = sample.loaded.set_index("row_id").loc[rid(4)]
    assert row["zone_key"] == "UNALLOCATED" and row["zone_raw"] == ""
    assert "ZONE_BLANK_UNALLOCATED" in codes_for(sample, 4)


def test_all_three_date_formats_parse(sample):
    loaded = sample.loaded.set_index("row_id")
    assert loaded.loc[rid(1), "registered_at"] == pd.Timestamp("2026-03-14 08:12")
    assert loaded.loc[rid(2), "registered_at"] == pd.Timestamp("2026-03-14 09:00")  # 12-hour clock
    assert loaded.loc[rid(3), "registered_at"] == pd.Timestamp("2026-03-14 09:00")  # ISO


def test_registration_month_follows_registration_not_file(sample):
    row = sample.loaded.set_index("row_id").loc[rid(22)]  # registered 28 Feb, in the March file
    assert str(row["registration_month"]) == "2026-02-01" and bool(row["file_month_mismatch"])
    assert "FILE_MONTH_MISMATCH" in codes_for(sample, 22)


# ------------------------------------------------------------------ flags
def test_resolved_before_registered_is_flagged_but_loaded(sample):
    assert "RESOLVED_BEFORE_REGISTERED" in codes_for(sample, 23)
    assert rid(23) in set(sample.loaded["row_id"])


def test_open_status_with_close_date_is_flagged(sample):
    assert "STATUS_DATE_CONFLICT" in codes_for(sample, 24)
    assert rid(24) in set(sample.loaded["row_id"])


# ------------------------------------------------------------------ TEST / billing / duplicates
def test_test_records_are_loaded_but_excluded(sample):
    loaded = sample.loaded.set_index("row_id")
    assert loaded.loc[rid(5), "measure_scope"] == "EXCLUDED_TEST"
    assert "EXCLUDED_TEST_RECORD" in codes_for(sample, 5)


def test_billing_complaints_are_loaded_but_excluded(sample):
    assert sample.loaded.set_index("row_id").loc[rid(6), "measure_scope"] == "EXCLUDED_BILLING"
    assert "EXCLUDED_BILLING_COMPLAINT" in codes_for(sample, 6)


def test_duplicate_channel_entry_counts_once_and_keeps_traceability(sample):
    loaded = sample.loaded.set_index("row_id")
    first, second = loaded.loc[rid(7)], loaded.loc[rid(8)]
    assert first["measure_scope"] == "IN_SCOPE" and not first["is_duplicate"]
    assert second["measure_scope"] == "EXCLUDED_DUPLICATE" and second["is_duplicate"]
    assert second["duplicate_of_row_id"] == rid(7)
    assert first["duplicate_entry_count"] == second["duplicate_entry_count"] == 2
    assert {first["source_channel"], second["source_channel"]} == {
        "APP",
        "PHONE",
    }  # channels preserved
    in_scope_ids = loaded[loaded["measure_scope"] == "IN_SCOPE"]["complaint_no"]
    assert (in_scope_ids == "KJ900007").sum() == 1


def test_test_row_sharing_a_complaint_number_is_not_a_duplicate_of_a_real_complaint(sample):
    loaded = sample.loaded.set_index("row_id")
    assert (
        loaded.loc[rid(1), "measure_scope"] == "IN_SCOPE" and not loaded.loc[rid(1), "is_duplicate"]
    )
    assert (
        loaded.loc[rid(16), "measure_scope"] == "EXCLUDED_TEST"
        and not loaded.loc[rid(16), "is_duplicate"]
    )


def test_conflicting_duplicates_are_both_set_aside(sample):
    assert "CONFLICTING_DUPLICATE_ID" in codes_for(sample, 17) & codes_for(sample, 18)
    assert {rid(17), rid(18)} <= set(sample.quarantine["row_id"])


def test_billing_duplicate_stays_billing_scope(settings):
    rows = [make_row(1, COMP_TYPE="BILLING"), make_row(1, COMP_TYPE="BILLING", SOURCE="PHONE")]
    loaded = check_rows(settings, rows).loaded
    assert (
        set(loaded["measure_scope"]) == {"EXCLUDED_BILLING"} and loaded["is_duplicate"].sum() == 1
    )


def test_locality_variants_share_a_key(sample):
    assert sample.loaded.set_index("row_id").loc[rid(1), "locality_key"] == "rishinagar"
    assert (
        locality_key(pd.Series(["Nana kheda", "Nanakheda", "NANAKHEDA", "nana-kheda"])).nunique()
        == 1
    )
    assert locality_key(pd.Series(["Freeganj", "freeganj"])).nunique() == 1


# ------------------------------------------------------------------ file-level anomaly
def test_shifted_timestamps_are_flagged_not_altered(settings):
    rows = [make_row(i, REG_DT="05-03-2026 03:00", CLOSE_DT="") for i in range(1, 61)]
    for i, r in enumerate(rows, 1):
        r["STATUS"] = "OPEN"
        r["COMP_NO"] = f"KJ{i:06d}"
    result = check_rows(settings, rows)
    assert any(w.startswith("FILE_TIMESTAMP_ANOMALY") for w in result.file_warnings)
    assert (result.loaded["registered_at"].dt.hour == 3).all()  # NOT silently corrected
    assert "FILE" in set(result.issues["scope"])


def test_normal_batch_hour_is_not_flagged(settings):
    rows = [
        make_row(i, REG_DT="05-03-2026 09:10", CLOSE_DT="", STATUS="OPEN") for i in range(1, 61)
    ]
    assert not check_rows(settings, rows).file_warnings


# ------------------------------------------------------------------ privacy
def test_no_personal_data_in_any_output(sample):
    blob = "".join(df.to_csv() for df in (sample.loaded, sample.quarantine, sample.issues)) + str(
        sample.file_warnings
    )
    assert not any(token in blob for token in SYNTHETIC_PII)
    for df in (sample.loaded, sample.quarantine):
        assert not {"CONSUMER", "MOBILE", "consumer", "mobile"} & set(df.columns)


# ------------------------------------------------------------------ helpers & contract
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ZONE 4", "ZONE 4"),
        ("Zone 4", "ZONE 4"),
        ("Z-04", "ZONE 4"),
        ("ZONE-4", "ZONE 4"),
        ("z 10", "ZONE 10"),
        ("ZONE 7A", "ZONE 7A"),
        ("Z-07b", "ZONE 7B"),
        ("", "UNALLOCATED"),
        ("  ", "UNALLOCATED"),
    ],
)
def test_normalise_zone(raw, expected):
    assert normalise_zone(pd.Series([raw]), "UNALLOCATED").iloc[0] == expected


@pytest.mark.parametrize("raw", ["Downtown", "ZONE", "ZONE 4C"])
def test_normalise_zone_rejects_garbage(raw):
    assert pd.isna(normalise_zone(pd.Series([raw]), "UNALLOCATED").iloc[0])


def test_parse_datetimes_is_strict(settings):
    s = pd.Series(
        [
            "14-03-2026 08:12",
            "14/03/26 09:00 AM",
            "2026-03-14T09:00:00",
            "2026/03/14",
            "",
            "31-02-2026 10:00",
        ]
    )
    out = parse_datetimes(s, settings.date_formats)
    assert out.notna().tolist() == [True, True, True, False, False, False]


def test_pandera_contract_rejects_bad_loaded_frames(settings, sample):
    schema = build_loaded_schema(settings)
    schema.validate(sample.loaded, lazy=True)  # the real output passes
    broken = sample.loaded.copy()
    broken.loc[broken["category_key"] == "TEST", "measure_scope"] = "IN_SCOPE"
    with pytest.raises(pa.errors.SchemaErrors):
        schema.validate(broken, lazy=True)
    broken = sample.loaded.copy()
    broken.loc[0, "zone_key"] = "ZONE 99"
    with pytest.raises(pa.errors.SchemaErrors):
        schema.validate(broken, lazy=True)
