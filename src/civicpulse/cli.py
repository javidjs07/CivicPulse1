"""Command-line interface: ``python -m civicpulse.cli <command>``.

Exit codes
----------
0  success
1  unexpected error
2  invalid command-line usage (argparse)
3  configuration error
4  no/ambiguous source files
5  data failure (rejected file, row-accounting or contract failure)
6  database error
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

from civicpulse import __version__
from civicpulse.config import ConfigError, Settings, load_settings
from civicpulse.ingestion.loader import SourceDiscoveryError, discover_files, read_source_file
from civicpulse.logging_config import configure_logging
from civicpulse.pipeline.runner import (
    NoInputFilesError,
    RunSummary,
    format_summary,
    load_targets,
    run_pipeline,
)
from civicpulse.validation.checks import parse_datetimes
from civicpulse.warehouse.database import Warehouse, WarehouseError

EXIT_OK, EXIT_ERROR, EXIT_CONFIG, EXIT_NO_INPUT, EXIT_DATA, EXIT_DB = 0, 1, 3, 4, 5, 6
logger = logging.getLogger("civicpulse.cli")


def emit(text: str = "") -> None:
    """User-facing output (kept separate from diagnostic logging)."""
    sys.stdout.write(text + "\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="civicpulse", description="CivicPulse service analytics pipeline"
    )
    parser.add_argument("--version", action="version", version=f"civicpulse {__version__}")
    parser.add_argument("--config", help="path to settings.yaml (default: config/settings.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--input", help="directory of monthly CSV files (default: data/raw)")
        p.add_argument("--db", help="DuckDB file (default: data/processed/civicpulse.duckdb)")

    run = sub.add_parser("run", help="validate, load and audit all monthly files")
    common(run)
    run.add_argument("--force", action="store_true", help="reload months whose file is unchanged")
    common(sub.add_parser("validate", help="dry run: check files and report; write nothing"))
    common(
        sub.add_parser(
            "inspect", help="profile source files without loading (no personal data shown)"
        )
    )
    common(sub.add_parser("init-db", help="create the database schema and seed dimensions"))
    return parser


def _cmd_run(settings: Settings, args: argparse.Namespace, *, dry_run: bool) -> int:
    summary: RunSummary = run_pipeline(
        settings,
        Path(args.input) if args.input else None,
        dry_run=dry_run,
        force=getattr(args, "force", False),
        database_file=Path(args.db) if args.db else None,
    )
    emit(format_summary(summary))
    return EXIT_DATA if summary.has_failures else EXIT_OK


def _cmd_inspect(settings: Settings, args: argparse.Namespace) -> int:
    input_dir = Path(args.input) if args.input else settings.input_dir
    files = discover_files(input_dir, settings)
    if not files:
        raise NoInputFilesError(f"No monthly CSV files found in {input_dir}")
    for source in files:
        raw = read_source_file(source, settings)
        emit(f"== {source.name}  (month {source.source_month})")
        emit(
            f"   encoding={raw.encoding} delimiter={raw.delimiter!r} size={raw.size_bytes} bytes sha256={raw.sha256[:12]}…"
        )
        emit(
            f"   rows read={raw.rows_read} blank lines skipped={raw.blank_lines_skipped} malformed rows={len(raw.malformed_rows)}"
        )
        if raw.structure_error:
            emit(f"   STRUCTURE ERROR: {raw.structure_error}")
            continue
        if raw.extra_columns:
            emit(f"   unrecognised columns (dropped unread): {len(raw.extra_columns)}")
        if raw.pii_columns_dropped:
            emit(
                f"   personal-data columns present and dropped unread: {', '.join(raw.pii_columns_dropped)}"
            )
        df = raw.records
        formats = Counter()
        for fmt in settings.date_formats:
            ok = parse_datetimes(df["REG_DT"], (fmt,)).notna().sum()
            formats[fmt] = int(ok)
        unparsed = int(
            (
                df["REG_DT"].ne("") & parse_datetimes(df["REG_DT"], settings.date_formats).isna()
            ).sum()
        )
        emit(f"   REG_DT formats: {dict(formats)} unparsed={unparsed}")
        reg = parse_datetimes(df["REG_DT"], settings.date_formats).dropna()
        if len(reg):
            emit(
                f"   REG_DT range {reg.min():%Y-%m-%d %H:%M} .. {reg.max():%Y-%m-%d %H:%M}; modal hour {int(reg.dt.hour.mode().iloc[0]):02d}:00"
            )
            off = int((reg.dt.strftime("%Y-%m") != source.source_month).sum())
            if off:
                emit(f"   rows registered outside the file month: {off}")
        emit(
            f"   distinct COMP_TYPE spellings={df['COMP_TYPE'].nunique()} ZONE spellings={df['ZONE'].nunique()} "
            f"blank zone={int(df['ZONE'].eq('').sum())} duplicate COMP_NO rows={int(df['COMP_NO'].duplicated(keep=False).sum())}"
        )
    targets, note = load_targets(input_dir, settings)
    emit(f"targets: {note}")
    return EXIT_OK


def _cmd_init_db(settings: Settings, args: argparse.Namespace) -> int:
    targets, note = load_targets(Path(args.input) if args.input else settings.input_dir, settings)
    with Warehouse(settings, Path(args.db) if args.db else None) as wh:
        wh.init_schema()
        wh.seed_dimensions(targets)
        counts = wh.table_counts()
        emit(f"Database ready: {wh.path}")
    emit(f"targets: {note}")
    for table, n in counts.items():
        emit(f"  {table:<24}{n:>8} rows")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    args = _build_parser().parse_args(argv)
    try:
        settings = load_settings(args.config)
        configure_logging(settings.log_level)
        if args.command == "run":
            return _cmd_run(settings, args, dry_run=False)
        if args.command == "validate":
            return _cmd_run(settings, args, dry_run=True)
        if args.command == "inspect":
            return _cmd_inspect(settings, args)
        return _cmd_init_db(settings, args)
    except ConfigError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return EXIT_CONFIG
    except (NoInputFilesError, SourceDiscoveryError) as exc:
        sys.stderr.write(
            f"Input error: {exc}\nHint: put monthly files named like KJSL_complaints_2026_03.csv in data/raw/, "
            "or try the synthetic demo: python -m civicpulse.cli run --input tests/fixtures/demo\n"
        )
        return EXIT_NO_INPUT
    except WarehouseError as exc:
        sys.stderr.write(f"Database error: {exc}\n")
        return EXIT_DB
    except Exception as exc:  # noqa: BLE001 - last-resort handler; details go to the log
        logger.exception("Unexpected failure")
        sys.stderr.write(f"Unexpected error ({type(exc).__name__}): {exc}\n")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
