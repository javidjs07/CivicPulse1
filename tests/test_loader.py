"""Ingestion: discovery, encodings, delimiters, structure, immutability, PII boundary."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from civicpulse.ingestion.loader import (
    SourceDiscoveryError,
    SourceFile,
    decode_bytes,
    detect_delimiter,
    discover_files,
    month_from_filename,
    read_source_file,
    sha256_of,
)
from tests.conftest import HEADER, SYNTHETIC_PII, make_row, write_month


def test_discovers_twelve_files_in_any_order_sorted_by_month(settings, tmp_path):
    months = [
        "2026-03",
        "2025-11",
        "2026-10",
        "2026-01",
        "2025-12",
        "2026-02",
        "2026-04",
        "2026-05",
        "2026-06",
        "2026-07",
        "2026-08",
        "2026-09",
    ]
    for month in months:  # created in scrambled order
        write_month(settings.input_dir, month, [make_row(1)])
    found = discover_files(settings.input_dir, settings)
    assert [f.source_month for f in found] == sorted(months)
    assert len(found) == 12


def test_targets_and_unmatched_names_are_not_treated_as_months(settings):
    write_month(settings.input_dir, "2026-01", [make_row(1)])
    (settings.input_dir / "KJSL_complaints_targets.csv").write_text(
        "COMP_TYPE,TIME_ALLOWED_HRS,CLOCK\n"
    )
    (settings.input_dir / "notes.csv").write_text("a,b\n")
    assert [f.source_month for f in discover_files(settings.input_dir, settings)] == ["2026-01"]


def test_two_files_for_one_month_is_an_error(settings):
    write_month(settings.input_dir, "2026-01", [make_row(1)])
    write_month(settings.input_dir, "2026-01", [make_row(1)], prefix="KJSL_corrected")
    with pytest.raises(SourceDiscoveryError, match="same month"):
        discover_files(settings.input_dir, settings)


def test_missing_input_directory_is_an_error(settings, tmp_path):
    with pytest.raises(SourceDiscoveryError):
        discover_files(tmp_path / "nope", settings)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("KJSL_complaints_2026_03.csv", "2026-03"),
        ("x_2025_11.csv", "2025-11"),
        ("KJSL_complaints_2026_13.csv", None),
        ("KJSL_complaints_targets.csv", None),
    ],
)
def test_month_from_filename(settings, name, expected):
    assert month_from_filename(name, settings) == expected


def test_reads_sample_fixture_and_counts_every_row(settings, sample_source):
    raw = read_source_file(sample_source, settings)
    assert raw.structure_error is None
    assert raw.rows_read == 24
    assert len(raw.records) == 23 and len(raw.malformed_rows) == 1  # one row has 12 fields
    assert raw.encoding == "utf-8-sig" and raw.delimiter == ","
    assert raw.sha256 == sha256_of(sample_source.path)


def test_personal_data_columns_never_leave_the_loader(settings, sample_source):
    raw = read_source_file(sample_source, settings)
    assert set(raw.pii_columns_dropped) == {"CONSUMER", "MOBILE"}
    assert not {"CONSUMER", "MOBILE"} & set(raw.records.columns)
    blob = raw.records.to_csv() + str(raw.header) + str(raw.malformed_rows)
    assert not any(token in blob for token in SYNTHETIC_PII)


def test_original_file_is_not_modified(settings, tmp_path):
    path = write_month(settings.input_dir, "2026-01", [make_row(i) for i in range(1, 6)])
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    read_source_file(SourceFile(path, "2026-01"), settings)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_missing_required_column_rejects_whole_file_but_counts_rows(settings):
    header = [c for c in HEADER if c != "ZONE"]
    path = write_month(
        settings.input_dir, "2026-01", [make_row(i) for i in range(1, 4)], header=header
    )
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert "ZONE" in raw.structure_error and raw.missing_columns == ["ZONE"]
    assert raw.rows_read == 3 and raw.records.empty and raw.all_row_numbers == [1, 2, 3]


def test_optional_resolved_dt_column_may_be_absent(settings):
    header = [c for c in HEADER if c != "RESOLVED_DT"]
    path = write_month(settings.input_dir, "2025-11", [make_row(1)], header=header)
    raw = read_source_file(SourceFile(path, "2025-11"), settings)
    assert raw.structure_error is None and raw.records.loc[0, "RESOLVED_DT"] == ""


def test_header_is_case_and_bom_insensitive_and_column_order_free(settings):
    header = ["zone", "comp_no", "reg_dt", "close_dt", "comp_type", "status", "source", "locality"]
    path = write_month(
        settings.input_dir, "2026-01", [make_row(1)], header=header, encoding="utf-8-sig"
    )
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.structure_error is None
    assert raw.records.loc[0, "COMP_NO"] == "KJ000001" and raw.records.loc[0, "ZONE"] == "ZONE 4"


def test_extra_columns_are_dropped_and_reported(settings):
    path = write_month(
        settings.input_dir,
        "2026-01",
        [make_row(1, **{"SURPRISE": "secret"})],
        header=[*HEADER, "SURPRISE"],
    )
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.extra_columns == ["SURPRISE"] and "SURPRISE" not in raw.records.columns


def test_cp1252_semicolon_file(settings):
    path = write_month(
        settings.input_dir,
        "2026-01",
        [make_row(1, LOCALITY="Caf\u00e9 Chowk")],
        encoding="cp1252",
        delimiter=";",
    )
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.encoding == "cp1252" and raw.delimiter == ";"
    assert raw.records.loc[0, "LOCALITY"] == "Caf\u00e9 Chowk"


def test_utf16_file_with_bom(settings):
    path = write_month(settings.input_dir, "2026-01", [make_row(1)], encoding="utf-16")
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.encoding == "utf-16" and raw.rows_read == 1


def test_blank_lines_are_skipped_not_counted(settings):
    path = write_month(settings.input_dir, "2026-01", [make_row(1), make_row(2)])
    path.write_bytes(path.read_bytes().replace(b"\r\nKJ000002", b"\r\n\r\n,,,,,,,,,,\r\nKJ000002"))
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.rows_read == 2 and raw.blank_lines_skipped == 2


def test_quoted_field_with_embedded_newline_is_one_row(settings):
    path = write_month(settings.input_dir, "2026-01", [make_row(1, LOCALITY="Line one\nLine two")])
    raw = read_source_file(SourceFile(path, "2026-01"), settings)
    assert raw.rows_read == 1 and "Line two" in raw.records.loc[0, "LOCALITY"]


def test_empty_file_is_a_structure_error(settings):
    path = settings.input_dir
    path.mkdir(parents=True)
    f = path / "KJSL_complaints_2026_01.csv"
    f.write_text("")
    raw = read_source_file(SourceFile(f, "2026-01"), settings)
    assert raw.structure_error and raw.rows_read == 0


def test_decode_and_delimiter_helpers():
    assert decode_bytes("a,b".encode("utf-8-sig"), ("utf-8-sig", "latin-1"))[1] == "utf-8-sig"
    assert decode_bytes(b"caf\xe9", ("utf-8-sig", "latin-1"))[1] == "latin-1"
    assert detect_delimiter("a|b|c\n1|2|3", (",", ";", "|")) == "|"
    assert detect_delimiter("abc", (",", ";")) == ","


def test_sha256_matches_hashlib(tmp_path: Path):
    f = tmp_path / "x.csv"
    f.write_bytes(b"hello")
    assert sha256_of(f) == hashlib.sha256(b"hello").hexdigest()
