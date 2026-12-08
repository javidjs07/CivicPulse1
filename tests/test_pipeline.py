"""Pipeline orchestration and CLI behaviour, exercised end to end on synthetic data."""

from __future__ import annotations

import dataclasses
import hashlib
import subprocess
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from civicpulse import cli
from civicpulse.pipeline.runner import NoInputFilesError, format_summary, run_pipeline
from tests.conftest import FIXTURES, ROOT, SYNTHETIC_PII, make_row, write_month


def _twelve_months(directory: Path) -> list[Path]:
    months = [f"2025-{m:02d}" for m in (11, 12)] + [f"2026-{m:02d}" for m in range(1, 11)]
    paths = []
    for month in months:
        rows = [
            make_row(
                i,
                REG_DT=f"05-{month[5:]}-{month[:4]} 09:30",
                CLOSE_DT="",
                STATUS="OPEN",
                COMP_NO=f"KJ{month[2:4]}{month[5:]}{i:02d}",
            )
            for i in range(1, 6)
        ]
        rows.append(make_row(99, ZONE="ZONE 99", COMP_NO=f"KJ{month[2:4]}{month[5:]}99"))
        paths.append(write_month(directory, month, rows))
    return paths


def _digest(paths):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def test_run_loads_twelve_months_with_exact_accounting(settings):
    paths = _twelve_months(settings.input_dir)
    summary = run_pipeline(settings)
    assert len(summary.outcomes) == 12 and not summary.has_failures
    assert (
        sum(o.rows_read for o in summary.outcomes)
        == sum(o.rows_loaded + o.rows_set_aside for o in summary.outcomes)
        == 72
    )
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        assert con.execute("SELECT COUNT(*) FROM fact_complaints").fetchone()[0] == 60
        assert con.execute(
            "SELECT SUM(rows_read) = SUM(rows_loaded + rows_set_aside) FROM load_audit"
        ).fetchone()[0]
    assert len(paths) == 12


def test_audit_records_required_run_log_fields(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2, ZONE="ZONE 99")])
    run_pipeline(settings)
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        row = con.execute("SELECT * FROM load_audit").df().iloc[0]
    assert row["source_file"] == "KJSL_complaints_2026_03.csv" and row["rows_read"] == 2
    assert (row["rows_loaded"], row["rows_set_aside"]) == (1, 1)
    assert (
        row["duration_seconds"] >= 0
        and pd.notna(row["started_at"])
        and pd.notna(row["finished_at"])
    )
    assert len(row["file_sha256"]) == 64 and bool(row["accounting_ok"])


def test_raw_files_are_never_modified(settings):
    paths = _twelve_months(settings.input_dir)
    before = _digest(paths)
    run_pipeline(settings)
    run_pipeline(settings, force=True)
    assert _digest(paths) == before


def test_second_run_skips_unchanged_months_and_changes_nothing(settings):
    write_month(settings.input_dir, "2026-03", [make_row(i) for i in range(1, 6)])
    run_pipeline(settings)
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        before = con.execute("SELECT * FROM fact_complaints ORDER BY row_id").df()
    second = run_pipeline(settings)
    assert [o.status for o in second.outcomes] == ["SKIPPED_ALREADY_LOADED"]
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        pd.testing.assert_frame_equal(
            before, con.execute("SELECT * FROM fact_complaints ORDER BY row_id").df()
        )


def test_force_reload_is_idempotent_and_marked_reprocess(settings):
    write_month(settings.input_dir, "2026-03", [make_row(i) for i in range(1, 6)])
    run_pipeline(settings)
    forced = run_pipeline(settings, force=True)
    assert forced.outcomes[0].status == "SUCCESS" and forced.outcomes[0].is_reprocess
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        assert con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT row_id) FROM fact_complaints"
        ).fetchone() == (5, 5)


def test_corrected_file_is_reprocessed_automatically(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2, ZONE="ZONE 99")])
    run_pipeline(settings)
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2)])  # client sends a fix
    again = run_pipeline(settings)
    assert again.outcomes[0].is_reprocess and again.outcomes[0].rows_set_aside == 0
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        assert con.execute("SELECT COUNT(*) FROM quarantined_rows").fetchone()[0] == 0


def test_earlier_month_unchanged_when_a_later_month_is_loaded(settings):
    write_month(
        settings.input_dir, "2026-04", [make_row(i, REG_DT="05-04-2026 09:00") for i in range(1, 6)]
    )
    run_pipeline(settings)
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        april = con.execute(
            "SELECT * FROM fact_complaints WHERE source_month='2026-04' ORDER BY row_id"
        ).df()
    write_month(
        settings.input_dir, "2026-10", [make_row(i, REG_DT="05-10-2026 09:00") for i in range(1, 4)]
    )
    run_pipeline(settings)
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        pd.testing.assert_frame_equal(
            april,
            con.execute(
                "SELECT * FROM fact_complaints WHERE source_month='2026-04' ORDER BY row_id"
            ).df(),
        )


def test_rejected_file_fails_run_but_other_months_still_load(settings):
    write_month(settings.input_dir, "2026-01", [make_row(i) for i in range(1, 4)])
    write_month(
        settings.input_dir,
        "2026-02",
        [make_row(i) for i in range(1, 4)],
        header=["COMP_NO", "REG_DT"],
    )
    summary = run_pipeline(settings)
    by_month = {o.source_month: o for o in summary.outcomes}
    assert by_month["2026-01"].status == "SUCCESS" and by_month["2026-02"].status == "REJECTED"
    assert by_month["2026-02"].rows_set_aside == 3 and summary.has_failures
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        assert (
            con.execute("SELECT status FROM load_audit WHERE source_month='2026-02'").fetchone()[0]
            == "REJECTED"
        )


def test_dry_run_writes_nothing(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1)])
    summary = run_pipeline(settings, dry_run=True)
    assert summary.outcomes[0].status == "VALIDATED"
    assert not settings.database_file.exists() and not settings.processed_dir.exists()


def test_no_input_files_raises(settings):
    settings.input_dir.mkdir(parents=True)
    with pytest.raises(NoInputFilesError):
        run_pipeline(settings)


def test_parquet_outputs_are_queryable_by_duckdb_and_contain_no_pii(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2, ZONE="ZONE 99")])
    run_pipeline(settings)
    parquet = settings.processed_dir / "complaints" / "complaints_2026_03.parquet"
    assert parquet.exists() and not list(settings.staging_dir.glob("*.tmp"))
    assert duckdb.sql(f"SELECT COUNT(*) FROM read_parquet('{parquet}')").fetchone()[0] == 1  # noqa: S608
    for file in settings.processed_dir.rglob("*.parquet"):
        assert not any(t.encode() in file.read_bytes() for t in SYNTHETIC_PII), file.name


def test_targets_file_populates_dim_categories_when_present(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1)])
    (settings.input_dir / "KJSL_complaints_targets.csv").write_text(
        "COMP_TYPE,TIME_ALLOWED_HRS,CLOCK\nLEAKAGE,20,WORKING\n"
    )
    summary = run_pipeline(settings)
    assert "1 categories" in summary.targets_note
    with duckdb.connect(str(settings.database_file), read_only=True) as con:
        assert (
            con.execute(
                "SELECT time_allowed_hrs FROM dim_categories WHERE category_key='LEAKAGE'"
            ).fetchone()[0]
            == 20
        )


def test_summary_text_is_readable_and_pii_free(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2, ZONE="ZONE 99")])
    text = format_summary(run_pipeline(settings))
    assert "Row accounting" in text and "OK" in text and "UNKNOWN_ZONE" in text
    assert not any(t in text for t in SYNTHETIC_PII)


def test_quality_note_is_written_without_pii(settings):
    write_month(settings.input_dir, "2026-03", [make_row(1), make_row(2, ZONE="ZONE 99")])
    run_pipeline(settings)
    note = (settings.reports_dir / "data_quality_2026-03.md").read_text()
    assert "UNKNOWN_ZONE" in note and "2026-03-000002" in note
    assert not any(t in note for t in SYNTHETIC_PII)


def test_logs_contain_no_pii(settings, caplog):
    write_month(settings.input_dir, "2026-03", [make_row(1)])
    with caplog.at_level("DEBUG"):
        run_pipeline(settings)
    assert not any(t in caplog.text for t in SYNTHETIC_PII)


# ----------------------------------------------------------------------------- CLI
@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    """Point every CLI output path at tmp_path so tests never touch the repository."""
    from civicpulse.config import load_settings

    def patched(config=None):
        base = load_settings(config, project_root=ROOT)
        return dataclasses.replace(
            base,
            processed_dir=tmp_path / "p",
            staging_dir=tmp_path / "s",
            reports_dir=tmp_path / "r",
            database_file=tmp_path / "cli.duckdb",
        )

    monkeypatch.setattr(cli, "load_settings", patched)
    return tmp_path


def test_cli_run_on_demo_data_succeeds_and_prints_summary(cli_env, capsys):
    assert cli.main(["run", "--input", str(FIXTURES / "demo")]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "Row accounting (read = loaded + set aside): OK" in out and "435 = 426 + 9" in out
    assert "FILE_TIMESTAMP_ANOMALY" in out and "Result: OK" in out
    assert not any(t in out for t in SYNTHETIC_PII)


def test_cli_exit_codes(cli_env, capsys):
    empty = cli_env / "empty"
    empty.mkdir()
    assert cli.main(["run", "--input", str(empty)]) == cli.EXIT_NO_INPUT
    assert cli.main(["run", "--input", str(cli_env / "missing")]) == cli.EXIT_NO_INPUT
    assert "Hint" in capsys.readouterr().err
    bad = cli_env / "bad"
    write_month(bad, "2026-01", [make_row(1)], header=["COMP_NO"])
    assert cli.main(["run", "--input", str(bad)]) == cli.EXIT_DATA


def test_cli_config_error_and_usage_error():
    assert cli.main(["--config", "does_not_exist.yaml", "run"]) == cli.EXIT_CONFIG
    with pytest.raises(SystemExit) as exc:
        cli.main(["bogus"])
    assert exc.value.code == 2


def test_cli_validate_inspect_and_init_db(cli_env, capsys):
    demo = str(FIXTURES / "demo")
    assert cli.main(["validate", "--input", demo]) == cli.EXIT_OK
    assert not (cli_env / "cli.duckdb").exists()  # validate is a dry run
    assert cli.main(["inspect", "--input", demo]) == cli.EXIT_OK
    inspect_out = capsys.readouterr().out
    assert "personal-data columns present and dropped unread" in inspect_out
    assert "modal hour 03:00" in inspect_out
    assert not any(t in inspect_out for t in SYNTHETIC_PII)
    assert cli.main(["init-db", "--input", demo]) == cli.EXIT_OK
    assert "dim_zones" in capsys.readouterr().out


def test_module_entry_point_runs_as_documented():
    """`python -m civicpulse.cli` is the documented one-command interface."""
    proc = subprocess.run(
        [sys.executable, "-m", "civicpulse.cli", "--version"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert proc.returncode == 0 and "civicpulse" in proc.stdout
