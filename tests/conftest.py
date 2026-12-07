"""Shared fixtures. All data is synthetic; no client data is used anywhere in the tests."""

from __future__ import annotations

import csv
import dataclasses
from collections.abc import Iterable
from pathlib import Path

import pytest

from civicpulse.config import Settings, load_settings
from civicpulse.ingestion.loader import SourceFile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
HEADER = [
    "COMP_NO",
    "REG_DT",
    "CLOSE_DT",
    "COMP_TYPE",
    "ZONE",
    "STATUS",
    "SOURCE",
    "CONSUMER",
    "MOBILE",
    "LOCALITY",
    "RESOLVED_DT",
]
SYNTHETIC_PII = ("SYNTH CONSUMER", "90000000")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Real configuration, but every output path redirected into tmp_path."""
    base = load_settings(project_root=ROOT)
    return dataclasses.replace(
        base,
        input_dir=tmp_path / "raw",
        staging_dir=tmp_path / "staging",
        processed_dir=tmp_path / "processed",
        reports_dir=tmp_path / "reports",
        database_file=tmp_path / "processed" / "test.duckdb",
        log_dir=tmp_path / "logs",
    )


def make_row(n: int = 1, **overrides: str) -> dict[str, str]:
    """A valid synthetic row; override any column."""
    row = {
        "COMP_NO": f"KJ{n:06d}",
        "REG_DT": "10-03-2026 09:00",
        "CLOSE_DT": "11-03-2026 10:00",
        "COMP_TYPE": "LEAKAGE",
        "ZONE": "ZONE 4",
        "STATUS": "CLOSED",
        "SOURCE": "APP",
        "CONSUMER": f"SYNTH CONSUMER {n:04d}",
        "MOBILE": f"90000{n:05d}",
        "LOCALITY": "Rishi Nagar",
        "RESOLVED_DT": "",
    }
    row.update(overrides)
    return row


def write_month(
    directory: Path,
    month: str,
    rows: Iterable[dict[str, str]],
    *,
    header: list[str] | None = None,
    encoding: str = "utf-8",
    delimiter: str = ",",
    prefix: str = "KJSL_complaints",
) -> Path:
    """Write a monthly CSV named ``<prefix>_<YYYY>_<MM>.csv``; ``month`` is ``YYYY-MM``."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{prefix}_{month.replace('-', '_')}.csv"
    cols = header or HEADER
    with path.open("w", newline="", encoding=encoding) as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerow(cols)
        for row in rows:
            writer.writerow([row.get(c, row.get(c.upper(), "")) for c in cols])
    return path


@pytest.fixture
def sample_source() -> SourceFile:
    """The hand-written fixture covering every rule, treated as the March 2026 file."""
    return SourceFile(FIXTURES / "sample_complaints.csv", "2026-03")


def rid(n: int, month: str = "2026-03") -> str:
    """Row id for data row ``n`` of a file for ``month``."""
    return f"{month}-{n:06d}"
