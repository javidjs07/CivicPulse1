"""End-to-end pipeline: discover -> read -> validate -> Parquet -> DuckDB -> audit."""

from __future__ import annotations

import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from civicpulse import __version__
from civicpulse.config import Settings, normalise_label
from civicpulse.ingestion.loader import SourceFile, discover_files, read_source_file, sha256_of
from civicpulse.pipeline.quality_note import build_note, write_note
from civicpulse.validation.checks import AccountingError, CheckResult, ContractViolation, run_checks
from civicpulse.warehouse.database import AuditRecord, Warehouse, WarehouseError, utc_now

logger = logging.getLogger(__name__)


class NoInputFilesError(Exception):
    """Raised when no monthly files are found."""


@dataclass
class FileOutcome:
    """What happened to one source file."""

    source_file: str
    source_month: str
    status: str  # SUCCESS | SKIPPED_ALREADY_LOADED | REJECTED | FAILED | VALIDATED (dry run)
    rows_read: int = 0
    rows_loaded: int = 0
    rows_loaded_corrected: int = 0
    rows_set_aside: int = 0
    rows_excluded: int = 0
    duration_seconds: float = 0.0
    is_reprocess: bool = False
    accounting_ok: bool = True
    warnings: list[str] = field(default_factory=list)
    message: str = ""
    reason_counts: dict[str, int] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.status in {"REJECTED", "FAILED"} or not self.accounting_ok


@dataclass
class RunSummary:
    """Result of a pipeline run."""

    run_id: str
    started_at: object
    dry_run: bool
    input_dir: Path
    database_file: Path | None
    outcomes: list[FileOutcome] = field(default_factory=list)
    targets_note: str = ""
    daily_rows: int | None = None

    @property
    def has_failures(self) -> bool:
        return any(o.failed for o in self.outcomes)


def new_run_id() -> str:
    """Sortable, unique run identifier (UTC timestamp + random suffix)."""
    return f"{utc_now():%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"


def load_targets(input_dir: Path, settings: Settings) -> tuple[pd.DataFrame | None, str]:
    """Read the targets file if present. Returns (frame or None, note). Never invents values."""
    path = input_dir / settings.targets_filename
    if not path.is_file():
        return (
            None,
            f"targets file '{settings.targets_filename}' not found in {input_dir}; target columns left NULL",
        )
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    frame.columns = [c.strip().upper() for c in frame.columns]
    needed = {"COMP_TYPE", "TIME_ALLOWED_HRS", "CLOCK"}
    if not needed <= set(frame.columns):
        return (
            None,
            f"targets file ignored: missing column(s) {sorted(needed - set(frame.columns))}",
        )
    alias = settings.category_alias_map
    frame["category_key"] = frame["COMP_TYPE"].map(normalise_label).map(alias)
    unknown = frame[frame["category_key"].isna()]["COMP_TYPE"].tolist()
    frame = frame.dropna(subset=["category_key"])
    out = pd.DataFrame(
        {
            "category_key": frame["category_key"],
            "time_allowed_hrs": pd.to_numeric(frame["TIME_ALLOWED_HRS"], errors="coerce"),
            "clock_type": frame["CLOCK"].str.strip().str.upper(),
        }
    ).dropna(subset=["time_allowed_hrs"])
    note = f"targets loaded for {len(out)} categories"
    if unknown:
        note += f"; unknown categories ignored: {unknown}"
    return out, note


def _write_parquet(frame: pd.DataFrame, settings: Settings, kind: str, source_month: str) -> Path:
    """Write via staging then atomically move into data/processed/<kind>/."""
    stem = f"{kind}_{source_month.replace('-', '_')}.parquet"
    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    target_dir = settings.processed_dir / kind
    target_dir.mkdir(parents=True, exist_ok=True)
    staged = settings.staging_dir / f"{stem}.tmp"
    out = frame.copy()
    for col in out.columns:
        if str(out[col].dtype).startswith("datetime64"):
            out[col] = out[col].astype("datetime64[us]")
    out.to_parquet(staged, index=False)
    final = target_dir / stem
    os.replace(staged, final)
    return final


def _outcome_from(
    check: CheckResult, source: SourceFile, status: str, duration: float, reprocess: bool
) -> FileOutcome:
    loaded = check.loaded
    excluded = int((loaded["measure_scope"] != "IN_SCOPE").sum()) if len(loaded) else 0
    corrected = int((loaded["disposition"] == "LOADED_CORRECTED").sum()) if len(loaded) else 0
    return FileOutcome(
        source_file=source.name,
        source_month=source.source_month,
        status=status,
        rows_read=check.rows_read,
        rows_loaded=check.rows_loaded,
        rows_loaded_corrected=corrected,
        rows_set_aside=check.rows_set_aside,
        rows_excluded=excluded,
        duration_seconds=duration,
        is_reprocess=reprocess,
        accounting_ok=check.accounting_ok,
        warnings=list(check.file_warnings),
        reason_counts=dict(check.reason_counts()),
    )


def run_pipeline(
    settings: Settings,
    input_dir: Path | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
    database_file: Path | None = None,
) -> RunSummary:
    """Run the pipeline over every monthly file in ``input_dir``.

    ``dry_run`` validates everything but writes nothing (no Parquet, no database).
    ``force`` reloads months whose file is unchanged since the last successful load.
    """
    source_dir = input_dir or settings.input_dir
    files = discover_files(source_dir, settings)
    if not files:
        raise NoInputFilesError(f"No monthly CSV files (…YYYY_MM.csv) found in {source_dir}")

    run_id = new_run_id()
    warehouse: Warehouse | None = None
    summary = RunSummary(
        run_id=run_id,
        started_at=utc_now(),
        dry_run=dry_run,
        input_dir=source_dir,
        database_file=None,
    )
    targets, summary.targets_note = load_targets(source_dir, settings)

    try:
        if not dry_run:
            warehouse = Warehouse(settings, database_file)
            summary.database_file = warehouse.path
            warehouse.init_schema()
            warehouse.seed_dimensions(targets)
        for source in files:
            summary.outcomes.append(
                _process_file(source, settings, run_id, warehouse, dry_run, force)
            )
        if warehouse is not None and any(o.status == "SUCCESS" for o in summary.outcomes):
            summary.daily_rows = warehouse.rebuild_daily_facts()
    finally:
        if warehouse is not None:
            warehouse.close()
    return summary


def _process_file(
    source: SourceFile,
    settings: Settings,
    run_id: str,
    warehouse: Warehouse | None,
    dry_run: bool,
    force: bool,
) -> FileOutcome:
    started = utc_now()
    t0 = time.perf_counter()
    logger.info("Processing %s (%s)", source.name, source.source_month)
    reprocess = False
    try:
        sha = sha256_of(source.path)
        if warehouse is not None:
            previous = warehouse.latest_successful_load(source.source_month)
            if previous and warehouse.month_has_rows(source.source_month):
                if previous["file_sha256"] == sha and not force:
                    outcome = FileOutcome(
                        source_file=source.name,
                        source_month=source.source_month,
                        status="SKIPPED_ALREADY_LOADED",
                        message="identical file already loaded; use --force to reload",
                    )
                    _audit(
                        warehouse,
                        run_id,
                        source,
                        outcome,
                        sha,
                        started,
                        t0,
                        enc=None,
                        delim=None,
                        size=source.path.stat().st_size,
                    )
                    return outcome
                reprocess = True

        raw = read_source_file(source, settings)
        check = run_checks(raw, settings)
        status = "REJECTED" if raw.structure_error else ("VALIDATED" if dry_run else "SUCCESS")
        outcome = _outcome_from(check, source, status, 0.0, reprocess)
        outcome.message = raw.structure_error or ""

        if warehouse is not None and not dry_run:
            if status == "SUCCESS":
                paths = {
                    "complaints": _write_parquet(
                        check.loaded, settings, "complaints", source.source_month
                    ),
                    "quarantine": _write_parquet(
                        check.quarantine, settings, "quarantine", source.source_month
                    ),
                    "issues": _write_parquet(check.issues, settings, "issues", source.source_month),
                }
                logger.debug("Parquet written: %s", {k: v.name for k, v in paths.items()})
                outcome.duration_seconds = time.perf_counter() - t0
                audit = _audit_record(
                    run_id,
                    source,
                    outcome,
                    raw.sha256,
                    started,
                    raw.encoding,
                    raw.delimiter,
                    raw.size_bytes,
                )
                warehouse.replace_month(
                    source.source_month, run_id, check.loaded, check.quarantine, check.issues, audit
                )
                note = build_note(
                    source.source_month,
                    source.name,
                    {
                        "read": outcome.rows_read,
                        "loaded": outcome.rows_loaded,
                        "corrected": outcome.rows_loaded_corrected,
                        "excluded": outcome.rows_excluded,
                        "aside": outcome.rows_set_aside,
                    },
                    check.issues,
                    outcome.warnings,
                )
                write_note(settings.reports_dir, source.source_month, note)
            else:  # REJECTED: nothing loaded, but the quarantine and the audit are still written
                _write_parquet(check.quarantine, settings, "quarantine", source.source_month)
                _audit(
                    warehouse,
                    run_id,
                    source,
                    outcome,
                    raw.sha256,
                    started,
                    t0,
                    raw.encoding,
                    raw.delimiter,
                    raw.size_bytes,
                )
        outcome.duration_seconds = time.perf_counter() - t0
        return outcome
    except (AccountingError, ContractViolation, WarehouseError, OSError, ValueError) as exc:
        logger.error("%s failed: %s", source.name, exc)
        outcome = FileOutcome(
            source_file=source.name,
            source_month=source.source_month,
            status="FAILED",
            message=f"{type(exc).__name__}: {exc}",
            accounting_ok=not isinstance(exc, AccountingError),
            duration_seconds=time.perf_counter() - t0,
            is_reprocess=reprocess,
        )
        if warehouse is not None:
            try:
                _audit(warehouse, run_id, source, outcome, None, started, t0, None, None, None)
            except WarehouseError:
                logger.exception("Could not record the failure in load_audit")
        return outcome


def _audit_record(
    run_id: str,
    source: SourceFile,
    o: FileOutcome,
    sha: str | None,
    started: object,
    enc: str | None,
    delim: str | None,
    size: int | None,
) -> AuditRecord:
    finished = utc_now()
    return AuditRecord(
        run_id=run_id,
        source_file=source.name,
        source_month=source.source_month,
        file_sha256=sha,
        file_size_bytes=size,
        encoding=enc,
        delimiter=delim,
        status=o.status,
        is_reprocess=o.is_reprocess,
        rows_read=o.rows_read,
        rows_loaded=o.rows_loaded,
        rows_loaded_corrected=o.rows_loaded_corrected,
        rows_set_aside=o.rows_set_aside,
        rows_excluded_measures=o.rows_excluded,
        accounting_ok=o.accounting_ok,
        warnings="; ".join(o.warnings) or None,
        message=o.message or None,
        started_at=started,  # type: ignore[arg-type]
        finished_at=finished,
        duration_seconds=o.duration_seconds,
        pipeline_version=__version__,
    )


def _audit(
    warehouse: Warehouse,
    run_id: str,
    source: SourceFile,
    o: FileOutcome,
    sha: str | None,
    started: object,
    t0: float,
    enc: str | None,
    delim: str | None,
    size: int | None,
) -> None:
    o.duration_seconds = time.perf_counter() - t0
    warehouse.insert_audit(_audit_record(run_id, source, o, sha, started, enc, delim, size))


def format_summary(summary: RunSummary) -> str:
    """Human-readable execution summary."""
    mode = "DRY RUN (nothing written)" if summary.dry_run else "LOAD"
    lines = [
        f"CivicPulse {mode}  run_id={summary.run_id}",
        f"input    : {summary.input_dir}",
        f"database : {summary.database_file or '-'}",
        f"targets  : {summary.targets_note}",
        "",
        f"{'file':<34}{'read':>7}{'loaded':>8}{'corr':>7}{'aside':>7}{'excl':>7}{'secs':>7}  status",
    ]
    totals = dict.fromkeys(("read", "loaded", "corr", "aside", "excl"), 0)
    for o in summary.outcomes:
        lines.append(
            f"{o.source_file:<34}{o.rows_read:>7}{o.rows_loaded:>8}{o.rows_loaded_corrected:>7}"
            f"{o.rows_set_aside:>7}{o.rows_excluded:>7}{o.duration_seconds:>7.2f}  {o.status}"
            + ("  (reprocess)" if o.is_reprocess else "")
        )
        for key, val in zip(
            totals,
            (
                o.rows_read,
                o.rows_loaded,
                o.rows_loaded_corrected,
                o.rows_set_aside,
                o.rows_excluded,
            ),
            strict=True,
        ):
            totals[key] += val
        for w in o.warnings:
            lines.append(f"    ! {w}")
        if o.message and o.status in {"FAILED", "REJECTED", "SKIPPED_ALREADY_LOADED"}:
            lines.append(f"    - {o.message}")
    lines += [
        f"{'TOTAL':<34}{totals['read']:>7}{totals['loaded']:>8}{totals['corr']:>7}{totals['aside']:>7}{totals['excl']:>7}",
        "",
    ]
    acct_ok = (
        all(o.accounting_ok for o in summary.outcomes)
        and totals["read"] == totals["loaded"] + totals["aside"]
    )
    lines.append(
        f"Row accounting (read = loaded + set aside): {'OK' if acct_ok else 'FAILED'}"
        f"  [{totals['read']} = {totals['loaded']} + {totals['aside']}]"
    )
    reasons: dict[str, int] = {}
    for o in summary.outcomes:
        for code, n in o.reason_counts.items():
            reasons[code] = reasons.get(code, 0) + n
    if reasons:
        lines.append("Findings by reason code (rows affected):")
        lines += [
            f"  {code:<30}{n:>8}" for code, n in sorted(reasons.items(), key=lambda kv: -kv[1])
        ]
    if summary.daily_rows is not None:
        lines.append(f"fact_daily_complaints rebuilt: {summary.daily_rows} rows")
    lines.append("Result: " + ("FAILURES - see above" if summary.has_failures else "OK"))
    return "\n".join(lines)
