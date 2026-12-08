"""DuckDB warehouse access.

All SQL lives in ``sql/`` (schema, daily metrics) or in small, parameterised statements
here. Loading a month is a single transaction that *replaces* that month's rows, which
is what makes re-loading and reprocessing safe (BRD R2).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from civicpulse.config import Settings

logger = logging.getLogger(__name__)

TABLES = (
    "dim_categories",
    "dim_zones",
    "dim_calendar",
    "load_audit",
    "fact_incidents",
    "fact_complaints",
    "fact_daily_complaints",
    "quarantined_rows",
    "data_quality_issues",
)


class WarehouseError(Exception):
    """Raised for database problems (missing SQL files, failed transactions)."""


@dataclass(frozen=True)
class AuditRecord:
    """One row of ``load_audit``."""

    run_id: str
    source_file: str
    source_month: str
    file_sha256: str | None
    file_size_bytes: int | None
    encoding: str | None
    delimiter: str | None
    status: str
    is_reprocess: bool
    rows_read: int
    rows_loaded: int
    rows_loaded_corrected: int
    rows_set_aside: int
    rows_excluded_measures: int
    accounting_ok: bool
    warnings: str | None
    message: str | None
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    pipeline_version: str


def utc_now() -> datetime:
    """Current UTC time as a naive datetime (stored in TIMESTAMP columns)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Warehouse:
    """Thin wrapper around a DuckDB connection."""

    def __init__(self, settings: Settings, database_file: Path | None = None) -> None:
        self._settings = settings
        self.path = database_file or settings.database_file
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.con = duckdb.connect(str(self.path))
        except duckdb.Error as exc:
            raise WarehouseError(f"Cannot open database {self.path}: {exc}") from exc

    def __enter__(self) -> Warehouse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self.con.close()

    # ------------------------------------------------------------------ schema
    def _read_sql(self, name: str) -> str:
        path = self._settings.sql_dir / name
        if not path.is_file():
            raise WarehouseError(f"SQL file not found: {path}")
        return path.read_text(encoding="utf-8")

    def init_schema(self) -> None:
        """Create all tables if they do not exist (idempotent)."""
        try:
            self.con.execute(self._read_sql("schema.sql"))
        except duckdb.Error as exc:
            raise WarehouseError(f"Schema creation failed: {exc}") from exc

    def seed_dimensions(self, targets: pd.DataFrame | None) -> None:
        """Insert dimension members from configuration; refresh non-key attributes.

        ``targets`` (category, hours, clock) may be ``None`` when the targets file was not
        supplied: target columns then stay NULL. Nothing is invented.
        """
        s = self._settings
        target_map: dict[str, tuple[int, str]] = {}
        if targets is not None:
            target_map = {
                r.category_key: (int(r.time_allowed_hrs), str(r.clock_type))
                for r in targets.itertuples()
            }
        for cat in s.categories:
            hours, clock = target_map.get(cat.key, (None, None))
            self.con.execute(
                "INSERT INTO dim_categories VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                [
                    cat.key,
                    cat.key.title(),
                    hours,
                    clock,
                    cat.key == "BILLING",
                    cat.key == "TEST",
                    cat.measure_scope,
                ],
            )
            self.con.execute(
                "UPDATE dim_categories SET time_allowed_hrs = ?, clock_type = ? WHERE category_key = ?",
                [hours, clock, cat.key],
            )
        for zone in s.zones:
            self.con.execute(
                "INSERT INTO dim_zones VALUES (?, ?, ?, ?, TRUE) ON CONFLICT DO NOTHING",
                [zone.key, zone.key.title(), zone.number, zone.reporting_zone],
            )
        self.con.execute(
            "INSERT INTO dim_zones VALUES (?, 'Unallocated', NULL, ?, FALSE) ON CONFLICT DO NOTHING",
            [s.unallocated_zone, s.unallocated_zone],
        )

    def ensure_calendar(self, start: date, end: date) -> None:
        """Add any missing dates between ``start`` and ``end`` (inclusive) to dim_calendar."""
        self.con.execute(
            """
            INSERT INTO dim_calendar
            SELECT d::DATE, year(d), month(d), date_trunc('month', d)::DATE, day(d), isodow(d),
                   dayname(d), isodow(d) <= 6, NULL, NULL
            FROM generate_series(?::DATE, ?::DATE, INTERVAL 1 DAY) AS t(d)
            ON CONFLICT DO NOTHING
            """,
            [start, end],
        )

    # ------------------------------------------------------------------ loading
    def latest_successful_load(self, source_month: str) -> dict[str, Any] | None:
        """Most recent successful, non-skipped load of a month (``None`` if never loaded)."""
        row = self.con.execute(
            """
            SELECT run_id, file_sha256, finished_at FROM load_audit
            WHERE source_month = ? AND status = 'SUCCESS'
            ORDER BY finished_at DESC LIMIT 1
            """,
            [source_month],
        ).fetchone()
        return (
            None
            if row is None
            else {"run_id": row[0], "file_sha256": row[1], "finished_at": row[2]}
        )

    def month_has_rows(self, source_month: str) -> bool:
        """True when fact_complaints or quarantined_rows hold data for the month."""
        n = self.con.execute(
            "SELECT (SELECT COUNT(*) FROM fact_complaints WHERE source_month = ?) "
            "+ (SELECT COUNT(*) FROM quarantined_rows WHERE source_month = ?)",
            [source_month, source_month],
        ).fetchone()
        return bool(n and n[0] > 0)

    def replace_month(
        self,
        source_month: str,
        run_id: str,
        loaded: pd.DataFrame,
        quarantine: pd.DataFrame,
        issues: pd.DataFrame,
        audit: AuditRecord,
    ) -> None:
        """Atomically replace one month's data and append the audit record."""
        con = self.con
        try:
            con.execute("BEGIN TRANSACTION")
            if len(loaded):
                closed_dates = loaded["closed_at"].dropna().dt.date
                last_day = max(
                    loaded["registered_date"].max(),
                    closed_dates.max() if len(closed_dates) else date.min,
                )
                self.ensure_calendar(loaded["registered_date"].min(), last_day)
            for table in ("fact_complaints", "quarantined_rows", "data_quality_issues"):
                con.execute(f"DELETE FROM {table} WHERE source_month = ?", [source_month])  # noqa: S608
            for table, frame in (
                ("fact_complaints", loaded),
                ("quarantined_rows", quarantine),
                ("data_quality_issues", issues),
            ):
                if len(frame):
                    out = frame.assign(load_run_id=run_id)
                    con.register("incoming", out)
                    con.execute(f"INSERT INTO {table} BY NAME SELECT * FROM incoming")  # noqa: S608
                    con.unregister("incoming")
            self.insert_audit(audit)
            con.execute("COMMIT")
        except Exception as exc:
            try:
                con.execute("ROLLBACK")
            except duckdb.Error:
                logger.debug("rollback skipped (no active transaction)")
            raise WarehouseError(
                f"Loading {source_month} failed and was rolled back: {exc}"
            ) from exc

    def insert_audit(self, record: AuditRecord) -> None:
        """Append one row to load_audit."""
        values = list(record.__dict__.values())
        self.con.execute(f"INSERT INTO load_audit VALUES ({', '.join('?' * len(values))})", values)  # noqa: S608

    def rebuild_daily_facts(self) -> int:
        """Rebuild fact_daily_complaints from sql/daily_metrics.sql; returns its row count."""
        try:
            self.con.execute(self._read_sql("daily_metrics.sql"))
        except duckdb.Error as exc:
            raise WarehouseError(f"Daily metrics rebuild failed: {exc}") from exc
        return int(self.con.execute("SELECT COUNT(*) FROM fact_daily_complaints").fetchone()[0])

    # ------------------------------------------------------------------ queries
    def table_counts(self) -> dict[str, int]:
        """Row count of every CivicPulse table (empty dict if the schema is missing)."""
        counts: dict[str, int] = {}
        for table in TABLES:
            try:
                counts[table] = int(self.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608
            except duckdb.CatalogException:
                return {}
        return counts

    def query(self, sql: str, params: list[Any] | None = None) -> pd.DataFrame:
        """Run a read query and return a DataFrame."""
        return self.con.execute(sql, params or []).df()
