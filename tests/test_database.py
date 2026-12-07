"""DuckDB warehouse: schema, dimensions, loading, idempotency, rollback, constraints."""

from __future__ import annotations

import duckdb
import pandas as pd
import pytest

from civicpulse.ingestion.loader import SourceFile, read_source_file
from civicpulse.validation.checks import run_checks
from civicpulse.warehouse.database import TABLES, AuditRecord, Warehouse, WarehouseError, utc_now
from tests.conftest import make_row, write_month


@pytest.fixture
def wh(settings):
    with Warehouse(settings) as warehouse:
        warehouse.init_schema()
        warehouse.seed_dimensions(None)
        yield warehouse


def _audit(
    run_id="r1", source_file="f.csv", month="2026-03", status="SUCCESS", read=1, loaded=1, aside=0
):
    now = utc_now()
    return AuditRecord(
        run_id,
        source_file,
        month,
        "abc",
        10,
        "utf-8-sig",
        ",",
        status,
        False,
        read,
        loaded,
        0,
        aside,
        0,
        read == loaded + aside,
        None,
        None,
        now,
        now,
        0.01,
        "test",
    )


def _load(wh, settings, rows, month="2026-03", run_id="r1"):
    path = write_month(settings.input_dir, month, rows)
    check = run_checks(read_source_file(SourceFile(path, month), settings), settings)
    wh.replace_month(
        month,
        run_id,
        check.loaded,
        check.quarantine,
        check.issues,
        _audit(
            run_id,
            path.name,
            month,
            read=check.rows_read,
            loaded=check.rows_loaded,
            aside=check.rows_set_aside,
        ),
    )
    return check


def test_schema_creates_all_proposed_tables(wh):
    names = {r[0] for r in wh.con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
    proposed = {
        "fact_complaints",
        "dim_categories",
        "dim_zones",
        "dim_calendar",
        "fact_daily_complaints",
        "fact_incidents",
        "load_audit",
        "data_quality_issues",
    }
    assert proposed <= names and set(TABLES) == names


def test_schema_is_idempotent(wh):
    wh.init_schema()
    wh.init_schema()
    assert wh.table_counts()["dim_zones"] == 15


def test_primary_and_foreign_keys_are_declared(wh):
    pks = {
        r[0]
        for r in wh.con.execute(
            "SELECT table_name FROM duckdb_constraints() WHERE constraint_type='PRIMARY KEY'"
        ).fetchall()
    }
    fks = {
        r[0]
        for r in wh.con.execute(
            "SELECT table_name FROM duckdb_constraints() WHERE constraint_type='FOREIGN KEY'"
        ).fetchall()
    }
    assert {
        "fact_complaints",
        "dim_zones",
        "dim_categories",
        "dim_calendar",
        "load_audit",
        "data_quality_issues",
    } <= pks
    assert {"fact_complaints", "fact_daily_complaints", "fact_incidents"} <= fks


def test_dimension_seed_without_targets_leaves_targets_null(wh):
    df = wh.query("SELECT * FROM dim_categories")
    assert len(df) == 9 and df["time_allowed_hrs"].isna().all()  # nothing fabricated
    assert not wh.query("SELECT * FROM dim_zones WHERE zone_key='UNALLOCATED'")[
        "is_allocated"
    ].iloc[0]
    assert (
        wh.query("SELECT reporting_zone_key FROM dim_zones WHERE zone_key='ZONE 7A'").iloc[0, 0]
        == "ZONE 7"
    )


def test_dimension_seed_with_targets_and_reseed_is_safe(wh, settings):
    targets = pd.DataFrame(
        {"category_key": ["LEAKAGE"], "time_allowed_hrs": [20.0], "clock_type": ["WORKING"]}
    )
    _load(wh, settings, [make_row(1)])
    wh.seed_dimensions(targets)
    wh.seed_dimensions(targets)  # referenced dimensions can be refreshed repeatedly
    row = wh.query(
        "SELECT time_allowed_hrs, clock_type FROM dim_categories WHERE category_key='LEAKAGE'"
    ).iloc[0]
    assert (row["time_allowed_hrs"], row["clock_type"]) == (20, "WORKING")


def test_calendar_marks_sundays_and_is_idempotent(wh):
    from datetime import date

    wh.ensure_calendar(date(2026, 3, 1), date(2026, 3, 31))
    wh.ensure_calendar(date(2026, 3, 15), date(2026, 4, 5))
    assert wh.table_counts()["dim_calendar"] == 36
    sunday = wh.query(
        "SELECT is_working_day, is_public_holiday FROM dim_calendar WHERE date_key='2026-03-01'"
    ).iloc[0]
    assert not sunday["is_working_day"] and pd.isna(
        sunday["is_public_holiday"]
    )  # holidays unknown, not guessed
    assert wh.query("SELECT is_working_day FROM dim_calendar WHERE date_key='2026-03-02'").iloc[
        0, 0
    ]


def test_insertion_matches_validation_output(wh, settings, sample_source):
    check = run_checks(read_source_file(sample_source, settings), settings)
    wh.replace_month(
        "2026-03",
        "r1",
        check.loaded,
        check.quarantine,
        check.issues,
        _audit(read=24, loaded=12, aside=12),
    )
    counts = wh.table_counts()
    assert counts["fact_complaints"] == check.rows_loaded == 12
    assert counts["quarantined_rows"] == check.rows_set_aside == 12
    assert counts["data_quality_issues"] == len(check.issues)
    audit = wh.query("SELECT * FROM load_audit").iloc[0]
    assert audit["rows_read"] == audit["rows_loaded"] + audit["rows_set_aside"]
    assert (
        wh.query("SELECT COUNT(*) AS n FROM fact_complaints WHERE load_run_id <> 'r1'")["n"].iloc[0]
        == 0
    )


def test_loading_a_month_twice_replaces_it_without_duplicates(wh, settings):
    rows = [make_row(i) for i in range(1, 6)]
    _load(wh, settings, rows, run_id="r1")
    before = wh.query("SELECT row_id, complaint_no, zone_key FROM fact_complaints ORDER BY row_id")
    _load(wh, settings, rows, run_id="r2")
    after = wh.query("SELECT row_id, complaint_no, zone_key FROM fact_complaints ORDER BY row_id")
    pd.testing.assert_frame_equal(before, after)
    assert wh.table_counts()["load_audit"] == 2  # the audit log is append-only


def test_reprocessing_a_corrected_file_replaces_old_rows(wh, settings):
    _load(wh, settings, [make_row(1), make_row(2, ZONE="ZONE 99")], run_id="r1")
    assert wh.table_counts()["quarantined_rows"] == 1
    _load(
        wh, settings, [make_row(1), make_row(2)], run_id="r2"
    )  # client supplies a corrected export
    assert wh.table_counts()["quarantined_rows"] == 0 and wh.table_counts()["fact_complaints"] == 2


def test_failed_load_rolls_back_and_keeps_existing_data(wh, settings):
    _load(wh, settings, [make_row(i) for i in range(1, 4)], run_id="r1")
    check = run_checks(
        read_source_file(
            SourceFile(write_month(settings.input_dir, "2026-03", [make_row(9)]), "2026-03"),
            settings,
        ),
        settings,
    )
    bad = check.loaded.assign(zone_key="ZONE 99")  # violates the dim_zones foreign key
    with pytest.raises(WarehouseError, match="rolled back"):
        wh.replace_month("2026-03", "r2", bad, check.quarantine, check.issues, _audit("r2"))
    assert wh.table_counts()["fact_complaints"] == 3
    assert wh.query("SELECT COUNT(*) AS n FROM load_audit WHERE run_id='r2'")["n"].iloc[0] == 0


def test_foreign_key_blocks_unknown_zone(wh, settings):
    check = _load(wh, settings, [make_row(1)])
    with pytest.raises(duckdb.ConstraintException):
        wh.con.execute("UPDATE fact_complaints SET zone_key='NOPE'")
    assert check.rows_loaded == 1


def test_months_can_be_loaded_in_any_order(settings, tmp_path):
    import dataclasses

    def build(order, name):
        s = dataclasses.replace(settings, database_file=tmp_path / name)
        with Warehouse(s) as w:
            w.init_schema()
            w.seed_dimensions(None)
            for month in order:
                _load(
                    w,
                    s,
                    [
                        make_row(i, REG_DT=f"05-{month[-2:]}-{month[:4]} 10:00", CLOSE_DT="")
                        for i in range(1, 4)
                    ],
                    month=month,
                )
            return w.query("SELECT row_id, registered_at FROM fact_complaints ORDER BY row_id")

    pd.testing.assert_frame_equal(
        build(["2026-01", "2026-02", "2026-03"], "a.duckdb"),
        build(["2026-03", "2026-01", "2026-02"], "b.duckdb"),
    )


def test_daily_metrics_count_only_in_scope_and_duplicates_once(wh, settings):
    rows = [
        make_row(1, REG_DT="02-03-2026 10:00", CLOSE_DT="03-03-2026 10:00"),
        make_row(2, REG_DT="02-03-2026 11:00", CLOSE_DT="", STATUS="OPEN"),
        make_row(
            2, REG_DT="02-03-2026 11:00", CLOSE_DT="", STATUS="OPEN", SOURCE="PHONE"
        ),  # channel duplicate
        make_row(3, COMP_TYPE="BILLING", REG_DT="02-03-2026 12:00", CLOSE_DT="", STATUS="OPEN"),
        make_row(4, COMP_TYPE="TEST", REG_DT="02-03-2026 12:00", CLOSE_DT="", STATUS="OPEN"),
    ]
    _load(wh, settings, rows)
    wh.rebuild_daily_facts()
    day = wh.query(
        "SELECT date_key, SUM(opened_count) o, SUM(closed_count) c, SUM(open_end_of_day_count) e "
        "FROM fact_daily_complaints GROUP BY date_key ORDER BY date_key"
    )
    assert day[["o", "c", "e"]].values.tolist() == [
        [2, 0, 2],
        [0, 1, 1],
    ]  # 2 complaints; 1 closed on the 3rd
    wh.rebuild_daily_facts()  # rebuild is repeatable
    assert wh.table_counts()["fact_daily_complaints"] == len(day)
    assert wh.query("SELECT SUM(opened_count) n FROM fact_daily_complaints")["n"].iloc[0] == 2


def test_open_backlog_never_negative_and_matches_row_level_truth(wh, settings):
    rows = [
        make_row(
            i, REG_DT=f"{1 + i % 5:02d}-03-2026 10:00", CLOSE_DT=f"{6 + i % 4:02d}-03-2026 10:00"
        )
        for i in range(1, 30)
    ]
    _load(wh, settings, rows)
    wh.rebuild_daily_facts()
    assert (
        wh.query("SELECT MIN(open_end_of_day_count) m FROM fact_daily_complaints")["m"].iloc[0] >= 0
    )
    last = wh.query(
        "SELECT SUM(open_end_of_day_count) n FROM fact_daily_complaints WHERE date_key = (SELECT MAX(date_key) FROM fact_daily_complaints)"
    )
    assert last["n"].iloc[0] == 0  # everything closed by the end


def test_no_personal_data_stored_in_any_table(wh, settings, sample_source):
    check = run_checks(read_source_file(sample_source, settings), settings)
    wh.replace_month(
        "2026-03",
        "r1",
        check.loaded,
        check.quarantine,
        check.issues,
        _audit(read=24, loaded=12, aside=12),
    )
    for table in TABLES:
        text = wh.query(f"SELECT * FROM {table}").to_csv()  # noqa: S608
        assert "SYNTH CONSUMER" not in text and "90000000" not in text, table
