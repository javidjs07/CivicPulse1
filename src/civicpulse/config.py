"""Typed configuration loaded from ``config/settings.yaml``.

Configuration is kept separate from code. Paths are resolved relative to the project
root (``CIVICPULSE_HOME`` or the current directory), never hard-coded.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


def normalise_label(value: str) -> str:
    """Normalise free text for matching: upper-case, single spaces, no trailing full stop."""
    collapsed = re.sub(r"\s+", " ", str(value)).strip().upper()
    return collapsed.rstrip(".").strip()


@dataclass(frozen=True)
class CategoryDef:
    """A canonical complaint category and its spelling variants."""

    key: str
    aliases: tuple[str, ...]
    measure_scope: str = "IN_SCOPE"


@dataclass(frozen=True)
class ZoneDef:
    """A canonical zone."""

    key: str
    number: int
    reporting_zone: str


@dataclass(frozen=True)
class Settings:
    """All runtime settings. Immutable once loaded."""

    project_root: Path
    input_dir: Path
    staging_dir: Path
    processed_dir: Path
    reports_dir: Path
    sql_dir: Path
    database_file: Path
    log_dir: Path
    filename_month_regex: str
    targets_filename: str
    encodings: tuple[str, ...]
    delimiters: tuple[str, ...]
    required_columns: tuple[str, ...]
    optional_columns: tuple[str, ...]
    pii_columns: tuple[str, ...]
    date_formats: tuple[str, ...]
    comp_no_pattern: str
    required_values: tuple[str, ...]
    valid_statuses: tuple[str, ...]
    valid_sources: tuple[str, ...]
    unallocated_zone: str
    expected_peak_hour: int
    peak_hour_tolerance: int
    peak_hour_min_rows: int
    zones: tuple[ZoneDef, ...]
    categories: tuple[CategoryDef, ...]
    business_rules: dict[str, Any] = field(default_factory=dict)
    log_level: str = "INFO"

    @property
    def expected_columns(self) -> tuple[str, ...]:
        """Non-personal columns the pipeline reads, in canonical order."""
        return (*self.required_columns, *self.optional_columns)

    @property
    def category_alias_map(self) -> dict[str, str]:
        """Normalised spelling variant -> canonical category key."""
        mapping: dict[str, str] = {}
        for category in self.categories:
            for alias in (category.key, *category.aliases):
                mapping[normalise_label(alias)] = category.key
        return mapping

    @property
    def category_scope_map(self) -> dict[str, str]:
        """Canonical category key -> default measure scope."""
        return {c.key: c.measure_scope for c in self.categories}

    @property
    def zone_keys(self) -> tuple[str, ...]:
        """Valid zone keys including the Unallocated bucket."""
        return (*(z.key for z in self.zones), self.unallocated_zone)


def _resolve(root: Path, value: str | os.PathLike[str]) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def load_settings(
    config_path: str | os.PathLike[str] | None = None,
    *,
    project_root: str | os.PathLike[str] | None = None,
    input_dir: str | os.PathLike[str] | None = None,
    database_file: str | os.PathLike[str] | None = None,
) -> Settings:
    """Load settings from YAML, applying environment-variable and argument overrides.

    Precedence (highest first): function arguments, ``CIVICPULSE_*`` environment
    variables, ``settings.yaml``.
    """
    root = Path(project_root or os.environ.get("CIVICPULSE_HOME") or Path.cwd()).resolve()
    cfg_file = _resolve(
        root, config_path or os.environ.get("CIVICPULSE_CONFIG", "config/settings.yaml")
    )
    if not cfg_file.is_file():
        raise ConfigError(f"Configuration file not found: {cfg_file}")
    try:
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Configuration file is not valid YAML: {exc}") from exc

    try:
        paths, ing, val = raw["paths"], raw["ingestion"], raw["validation"]
        zones = tuple(
            ZoneDef(
                key=str(z["key"]),
                number=int(z["number"]),
                reporting_zone=str(z.get("reporting_zone", z["key"])),
            )
            for z in raw["zones"]
        )
        categories = tuple(
            CategoryDef(
                key=str(key),
                aliases=tuple(spec.get("aliases", [])),
                measure_scope=str(spec.get("measure_scope", "IN_SCOPE")),
            )
            for key, spec in raw["categories"].items()
        )
        return Settings(
            project_root=root,
            input_dir=_resolve(
                root, input_dir or os.environ.get("CIVICPULSE_INPUT_DIR") or paths["input_dir"]
            ),
            staging_dir=_resolve(root, paths["staging_dir"]),
            processed_dir=_resolve(root, paths["processed_dir"]),
            reports_dir=_resolve(root, paths["reports_dir"]),
            sql_dir=_resolve(root, paths["sql_dir"]),
            database_file=_resolve(
                root,
                database_file
                or os.environ.get("CIVICPULSE_DATABASE_FILE")
                or paths["database_file"],
            ),
            log_dir=_resolve(root, paths["log_dir"]),
            filename_month_regex=str(ing["filename_month_regex"]),
            targets_filename=str(ing["targets_filename"]),
            encodings=tuple(ing["encodings"]),
            delimiters=tuple(ing["delimiters"]),
            required_columns=tuple(ing["required_columns"]),
            optional_columns=tuple(ing.get("optional_columns", [])),
            pii_columns=tuple(ing.get("pii_columns", [])),
            date_formats=tuple(ing["date_formats"]),
            comp_no_pattern=str(val["comp_no_pattern"]),
            required_values=tuple(val["required_values"]),
            valid_statuses=tuple(val["valid_statuses"]),
            valid_sources=tuple(val["valid_sources"]),
            unallocated_zone=str(val["unallocated_zone"]),
            expected_peak_hour=int(val["expected_peak_hour"]),
            peak_hour_tolerance=int(val["peak_hour_tolerance"]),
            peak_hour_min_rows=int(val["peak_hour_min_rows"]),
            zones=zones,
            categories=categories,
            business_rules=dict(raw.get("business_rules", {})),
            log_level=os.environ.get("CIVICPULSE_LOG_LEVEL", "INFO"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(
            f"Configuration is incomplete or malformed ({exc!r}) in {cfg_file}"
        ) from exc
