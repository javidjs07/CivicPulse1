"""Source-file discovery and reading.

Responsibilities:

* find monthly CSV exports (any order) and derive each file's month from its name;
* fingerprint each file (SHA-256) so a month is never loaded twice by accident;
* detect encoding and delimiter, and survive common CSV problems (BOM, CRLF, quoted
  line breaks, blank lines, short/long rows) without losing track of any row;
* drop personal-data columns *at the boundary*: CONSUMER and MOBILE values are never
  copied into the DataFrame that the rest of the pipeline sees.

Raw files are opened read-only and are never modified.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from civicpulse.config import Settings

logger = logging.getLogger(__name__)

_CHUNK = 1024 * 1024


class SourceDiscoveryError(Exception):
    """Raised when source files cannot be discovered unambiguously."""


@dataclass(frozen=True)
class SourceFile:
    """A monthly export on disk."""

    path: Path
    source_month: str  # "YYYY-MM"

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class RawFile:
    """The result of reading one source file (personal data already removed)."""

    source: SourceFile
    sha256: str
    size_bytes: int
    encoding: str
    delimiter: str
    header: list[str]
    missing_columns: list[str]
    extra_columns: list[str]
    records: pd.DataFrame  # well-formed rows only; all-string; includes ``source_row_number``
    malformed_rows: list[tuple[int, int]]  # (source_row_number, field_count)
    all_row_numbers: list[int]
    rows_read: int
    blank_lines_skipped: int
    structure_error: str | None = None
    pii_columns_dropped: list[str] = field(default_factory=list)


def month_from_filename(name: str, settings: Settings) -> str | None:
    """Return ``YYYY-MM`` parsed from a file name, or ``None`` if it does not match."""
    match = re.search(settings.filename_month_regex, name)
    if not match:
        return None
    year, month = int(match.group("year")), int(match.group("month"))
    return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None


def discover_files(input_dir: Path, settings: Settings) -> list[SourceFile]:
    """Find monthly CSV files in ``input_dir`` (non-recursive), sorted by month.

    Files whose names carry no ``YYYY_MM`` are skipped with a warning (this includes the
    targets file). Two files for one month are ambiguous and raise an error: supply only
    the intended file when reprocessing a correction.
    """
    if not input_dir.is_dir():
        raise SourceDiscoveryError(f"Input directory does not exist: {input_dir}")
    found: dict[str, list[Path]] = {}
    for path in sorted(input_dir.glob("*.csv")):
        if path.name == settings.targets_filename:
            continue
        month = month_from_filename(path.name, settings)
        if month is None:
            logger.warning("Skipping %s: file name has no YYYY_MM month", path.name)
            continue
        found.setdefault(month, []).append(path)
    clashes = {m: [p.name for p in ps] for m, ps in found.items() if len(ps) > 1}
    if clashes:
        raise SourceDiscoveryError(f"More than one file for the same month: {clashes}")
    return [SourceFile(ps[0], month) for month, ps in sorted(found.items())]


def sha256_of(path: Path) -> str:
    """SHA-256 of a file's bytes (streamed)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def decode_bytes(data: bytes, encodings: tuple[str, ...]) -> tuple[str, str]:
    """Decode ``data`` trying UTF-16 (only if a BOM is present), then each configured encoding."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16"), "utf-16"
    last_error: UnicodeDecodeError | None = None
    for encoding in encodings:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError as exc:
            last_error = exc
    raise ValueError(f"Could not decode file with {encodings}: {last_error}")


def detect_delimiter(text: str, candidates: tuple[str, ...]) -> str:
    """Pick the candidate delimiter that occurs most often in the first non-blank line."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    counts = {d: first.count(d) for d in candidates}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else candidates[0]


def _normalise_header(cell: str) -> str:
    return re.sub(r"\s+", "_", cell.replace("\ufeff", "").strip().upper())


def read_source_file(source: SourceFile, settings: Settings) -> RawFile:
    """Read one monthly export into a :class:`RawFile`.

    Never raises for bad *content*: structural problems are reported through
    ``structure_error`` / ``malformed_rows`` so that every row remains accounted for.
    """
    path = source.path
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    text, encoding = decode_bytes(data, settings.encodings)
    del data
    delimiter = detect_delimiter(text, settings.delimiters)

    def rejected(
        error: str,
        *,
        header: list[str] | None = None,
        missing: list[str] | None = None,
        row_numbers: list[int] | None = None,
    ) -> RawFile:
        numbers = row_numbers or []
        return RawFile(
            source=source,
            sha256=sha,
            size_bytes=path.stat().st_size,
            encoding=encoding,
            delimiter=delimiter,
            header=header or [],
            missing_columns=missing or [],
            extra_columns=[],
            records=pd.DataFrame(columns=[*settings.expected_columns, "source_row_number"]),
            malformed_rows=[],
            all_row_numbers=numbers,
            rows_read=len(numbers),
            blank_lines_skipped=0,
            structure_error=error,
        )

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        rows = list(reader)
    except csv.Error as exc:
        return rejected(f"CSV could not be parsed: {exc}")
    del text

    header_idx = next((i for i, r in enumerate(rows) if any(c.strip() for c in r)), None)
    if header_idx is None:
        return rejected("File is empty (no header row)")
    header = [_normalise_header(c) for c in rows[header_idx]]
    body = rows[header_idx + 1 :]

    wanted = list(settings.expected_columns)
    missing = [c for c in settings.required_columns if c not in header]
    known = {*wanted, *settings.pii_columns}
    extra = [c for c in header if c and c not in known]
    pii_present = [c for c in settings.pii_columns if c in header]

    data_rows: list[tuple[int, list[str]]] = []
    blank = 0
    for raw_row in body:
        if not any(cell.strip() for cell in raw_row):
            blank += 1
            continue
        data_rows.append((len(data_rows) + 1, raw_row))
    all_numbers = [n for n, _ in data_rows]

    if missing:
        return rejected(
            f"Missing required column(s): {', '.join(missing)}",
            header=[c for c in header if c in known],
            missing=missing,
            row_numbers=all_numbers,
        )

    positions = {col: header.index(col) for col in wanted if col in header}
    width = len(header)
    good: list[list[str]] = []
    malformed: list[tuple[int, int]] = []
    for number, raw_row in data_rows:
        if len(raw_row) != width:
            malformed.append((number, len(raw_row)))
            continue
        good.append(
            [
                *(raw_row[positions[c]].strip() if c in positions else "" for c in wanted),
                str(number),
            ]
        )
    records = pd.DataFrame(good, columns=[*wanted, "source_row_number"], dtype="object")
    records["source_row_number"] = records["source_row_number"].astype(int)

    return RawFile(
        source=source,
        sha256=sha,
        size_bytes=path.stat().st_size,
        encoding=encoding,
        delimiter=delimiter,
        header=[c for c in header if c in known],
        missing_columns=[],
        extra_columns=extra,
        records=records,
        malformed_rows=malformed,
        all_row_numbers=all_numbers,
        rows_read=len(all_numbers),
        blank_lines_skipped=blank,
        pii_columns_dropped=pii_present,
    )
