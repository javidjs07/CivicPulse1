"""Row-level validation, documented corrections, deduplication and quarantine.

Every source row ends in exactly one *disposition*:

* ``LOADED``            - valid, loaded unchanged;
* ``LOADED_CORRECTED``  - valid, loaded after rule-based, documented corrections;
* ``SET_ASIDE``         - quarantined with one or more reason codes.

Loaded rows additionally carry a ``measure_scope`` (``IN_SCOPE`` or an ``EXCLUDED_*``
value) that tells business measures whether to count them. Nothing is silently deleted
and nothing is silently corrected: every change or exclusion has a reason code in the
returned ``issues`` table. Personal data never reaches this module.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pandera.pandas as pa

from civicpulse.config import Settings, normalise_label
from civicpulse.ingestion.loader import RawFile
from civicpulse.validation import reason_codes as rc

logger = logging.getLogger(__name__)

DISPOSITIONS = ("LOADED", "LOADED_CORRECTED", "SET_ASIDE")
MEASURE_SCOPES = ("IN_SCOPE", "EXCLUDED_TEST", "EXCLUDED_BILLING", "EXCLUDED_DUPLICATE")

_ZONE_PATTERN = re.compile(r"^(?:ZONE|Z)[\s-]*0*(\d{1,2})\s*([AB])?$")


class ContractViolation(Exception):
    """Raised when rows classified as valid break the Pandera output contract (a bug)."""


class AccountingError(Exception):
    """Raised when rows read != rows loaded + rows set aside (a bug or lost data)."""


@dataclass
class CheckResult:
    """Outcome of validating one file."""

    loaded: pd.DataFrame
    quarantine: pd.DataFrame
    issues: pd.DataFrame
    rows_read: int
    file_warnings: list[str] = field(default_factory=list)

    @property
    def rows_loaded(self) -> int:
        return len(self.loaded)

    @property
    def rows_set_aside(self) -> int:
        return len(self.quarantine)

    @property
    def accounting_ok(self) -> bool:
        """BRD R6: rows read = rows loaded + rows set aside."""
        return self.rows_read == self.rows_loaded + self.rows_set_aside

    def reason_counts(self) -> Counter[str]:
        """Number of rows affected per reason code."""
        if self.issues.empty:
            return Counter()
        return Counter(self.issues.groupby("reason_code")["issue_id"].nunique().to_dict())


# ----------------------------------------------------------------------------- helpers
def parse_datetimes(series: pd.Series, formats: tuple[str, ...]) -> pd.Series:
    """Parse strings strictly, trying each format in turn. Unparseable/blank -> ``NaT``."""
    parsed = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    for fmt in formats:
        pending = series.ne("") & parsed.isna()
        if not pending.any():
            break
        parsed.loc[pending] = pd.to_datetime(series[pending], format=fmt, errors="coerce")
    return parsed


def normalise_zone(raw: pd.Series, unallocated: str) -> pd.Series:
    """Normalise zone text. Blank -> Unallocated; unrecognisable -> NaN (-> UNKNOWN_ZONE)."""
    upper = raw.str.upper().str.replace(r"\s+", " ", regex=True).str.strip()
    parts = upper.str.extract(_ZONE_PATTERN)
    zone = (
        "ZONE " + parts[0].fillna("").map(lambda n: str(int(n)) if n else "") + parts[1].fillna("")
    )
    zone = zone.where(parts[0].notna(), np.nan)
    return zone.mask(upper.eq(""), unallocated)


def locality_key(raw: pd.Series) -> pd.Series:
    """Derived join key for free-text localities: case-folded, punctuation/space removed."""
    return raw.str.casefold().str.replace(r"[\W_]+", "", regex=True)


class _Collector:
    """Accumulates (row position, reason code, field, detail) findings."""

    def __init__(self) -> None:
        self._frames: list[pd.DataFrame] = []

    def add(self, code: str, mask: pd.Series, field_name: str, detail: pd.Series | str) -> None:
        if not mask.any():
            return
        positions = np.flatnonzero(mask.to_numpy())
        detail_values = detail[mask].to_numpy() if isinstance(detail, pd.Series) else detail
        self._frames.append(
            pd.DataFrame(
                {
                    "pos": positions,
                    "reason_code": code,
                    "field": field_name,
                    "detail": detail_values,
                }
            )
        )

    def frame(self) -> pd.DataFrame:
        if not self._frames:
            return pd.DataFrame(columns=["pos", "reason_code", "field", "detail"])
        return pd.concat(self._frames, ignore_index=True)


# ------------------------------------------------------------------- Pandera contracts
def build_loaded_schema(settings: Settings) -> pa.DataFrameSchema:
    """Pandera contract that every *loaded* row must satisfy (a guard against pipeline bugs)."""
    categories = [c.key for c in settings.categories]
    return pa.DataFrameSchema(
        {
            "row_id": pa.Column(str, unique=True, nullable=False),
            "complaint_no": pa.Column(str, pa.Check.str_matches(settings.comp_no_pattern)),
            "registered_at": pa.Column("datetime64[ns]", nullable=False),
            "closed_at": pa.Column("datetime64[ns]", nullable=True),
            "resolved_at": pa.Column("datetime64[ns]", nullable=True),
            "category_key": pa.Column(str, pa.Check.isin(categories)),
            "zone_key": pa.Column(str, pa.Check.isin(list(settings.zone_keys))),
            "status": pa.Column(str, pa.Check.isin(list(settings.valid_statuses))),
            "source_channel": pa.Column(str, pa.Check.isin(list(settings.valid_sources))),
            "disposition": pa.Column(str, pa.Check.isin(["LOADED", "LOADED_CORRECTED"])),
            "measure_scope": pa.Column(str, pa.Check.isin(MEASURE_SCOPES)),
            "is_duplicate": pa.Column(bool),
        },
        checks=[
            pa.Check(
                lambda df: df["closed_at"].isna() | (df["closed_at"] >= df["registered_at"]),
                error="closed_at must not precede registered_at",
            ),
            pa.Check(
                lambda df: (
                    ~df["category_key"].isin(["TEST", "BILLING"])
                    | (df["measure_scope"] != "IN_SCOPE")
                ),
                error="TEST and BILLING rows must never be IN_SCOPE",
            ),
            pa.Check(
                lambda df: ~df["is_duplicate"] | df["duplicate_of_row_id"].notna(),
                error="duplicate rows must reference their canonical row",
            ),
        ],
        strict=False,
    )


def _raw_contract(settings: Settings) -> pa.DataFrameSchema:
    """Loader output contract: all expected columns present, all values strings."""
    cols = {c: pa.Column(str, nullable=False) for c in settings.expected_columns}
    cols["source_row_number"] = pa.Column(int, nullable=False)
    return pa.DataFrameSchema(cols, strict=False)


# --------------------------------------------------------------------------- main API
def run_checks(raw: RawFile, settings: Settings) -> CheckResult:
    """Validate one file and return loaded rows, quarantined rows and an issue log."""
    month = raw.source.source_month
    sha, fname = raw.sha256, raw.source.name

    def rid(n: int) -> str:
        return f"{month}-{n:06d}"

    def base_quarantine(rows: list[tuple[int, str]], code: str) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "row_id": [rid(n) for n, _ in rows],
                "source_month": month,
                "source_file": fname,
                "source_row_number": [n for n, _ in rows],
                "file_sha256": sha,
                "reason_codes": code,
                "reason_details": [d for _, d in rows],
            }
        )

    def issues_from(quarantine_rows: pd.DataFrame, code: str, field_name: str) -> pd.DataFrame:
        spec = rc.get(code)
        return pd.DataFrame(
            {
                "issue_id": quarantine_rows["row_id"] + "|" + code + "|" + field_name,
                "row_id": quarantine_rows["row_id"],
                "source_month": month,
                "source_file": fname,
                "source_row_number": quarantine_rows["source_row_number"],
                "scope": "ROW",
                "reason_code": code,
                "severity": spec.severity.value,
                "effect": spec.effect.value,
                "field": field_name,
                "detail": quarantine_rows["reason_details"],
                "disposition": "SET_ASIDE",
            }
        )

    # ---- whole-file structural rejection: every row is set aside, none is lost --------
    if raw.structure_error:
        q = base_quarantine(
            [(n, raw.structure_error) for n in raw.all_row_numbers], "INVALID_RECORD_STRUCTURE"
        )
        return CheckResult(
            loaded=pd.DataFrame(),
            quarantine=q,
            issues=issues_from(q, "INVALID_RECORD_STRUCTURE", "FILE"),
            rows_read=raw.rows_read,
            file_warnings=[f"FILE REJECTED: {raw.structure_error}"],
        )

    _raw_contract(settings).validate(raw.records)
    df = raw.records.reset_index(drop=True).copy()
    n_total = len(df)
    collector = _Collector()
    set_aside = pd.Series(False, index=df.index)
    corrections: dict[str, pd.Series] = {}

    def fail(code: str, mask: pd.Series, field_name: str, detail: pd.Series | str) -> None:
        nonlocal set_aside
        set_aside = set_aside | mask
        collector.add(code, mask, field_name, detail)

    def correct(code: str, mask: pd.Series, field_name: str, detail: pd.Series | str) -> None:
        collector.add(code, mask, field_name, detail)
        corrections[f"{code}:{field_name}"] = mask

    # ---- required values ---------------------------------------------------------------
    for column in settings.required_values:
        fail("MISSING_REQUIRED_VALUE", df[column].eq(""), column, f"{column} is blank")

    # ---- identifier --------------------------------------------------------------------
    bad_id = df["COMP_NO"].ne("") & ~df["COMP_NO"].str.match(settings.comp_no_pattern)
    fail(
        "INVALID_RECORD_STRUCTURE", bad_id, "COMP_NO", "COMP_NO does not match the expected pattern"
    )

    # ---- dates -------------------------------------------------------------------------
    reg = parse_datetimes(df["REG_DT"], settings.date_formats)
    close = parse_datetimes(df["CLOSE_DT"], settings.date_formats)
    resolved = parse_datetimes(df["RESOLVED_DT"], settings.date_formats)
    for col, parsed in (("REG_DT", reg), ("CLOSE_DT", close), ("RESOLVED_DT", resolved)):
        bad = df[col].ne("") & parsed.isna()
        fail("INVALID_DATE_FORMAT", bad, col, f"{col} is not in a recognised date format")

    # ---- category ----------------------------------------------------------------------
    norm_cat = df["COMP_TYPE"].map(normalise_label)
    cat_key = norm_cat.map(settings.category_alias_map)
    unknown_cat = df["COMP_TYPE"].ne("") & cat_key.isna()
    fail(
        "UNKNOWN_COMPLAINT_CATEGORY",
        unknown_cat,
        "COMP_TYPE",
        "COMP_TYPE '" + df["COMP_TYPE"] + "' is not a known category",
    )
    variant = cat_key.notna() & df["COMP_TYPE"].ne(cat_key)
    correct(
        "CATEGORY_VARIANT_MAPPED",
        variant,
        "COMP_TYPE",
        "'" + df["COMP_TYPE"] + "' -> '" + cat_key.fillna("") + "'",
    )

    # ---- zone --------------------------------------------------------------------------
    zone_key = normalise_zone(df["ZONE"], settings.unallocated_zone)
    unknown_zone = zone_key.isna() | (zone_key.notna() & ~zone_key.isin(settings.zone_keys))
    fail("UNKNOWN_ZONE", unknown_zone, "ZONE", "ZONE '" + df["ZONE"] + "' is not a known zone")
    blank_zone = df["ZONE"].eq("")
    correct(
        "ZONE_BLANK_UNALLOCATED",
        blank_zone,
        "ZONE",
        "blank ZONE reported as " + settings.unallocated_zone,
    )
    zone_fmt = ~blank_zone & ~unknown_zone & df["ZONE"].ne(zone_key)
    correct(
        "ZONE_FORMAT_NORMALISED",
        zone_fmt,
        "ZONE",
        "'" + df["ZONE"] + "' -> '" + zone_key.fillna("") + "'",
    )

    # ---- status and source -------------------------------------------------------------
    status = df["STATUS"].map(normalise_label)
    bad_status = df["STATUS"].ne("") & ~status.isin(settings.valid_statuses)
    fail(
        "INVALID_STATUS",
        bad_status,
        "STATUS",
        "STATUS '" + df["STATUS"] + "' is not a known status",
    )
    correct(
        "CASE_NORMALISED",
        df["STATUS"].ne("") & ~bad_status & df["STATUS"].ne(status),
        "STATUS",
        "'" + df["STATUS"] + "' -> '" + status + "'",
    )
    source = df["SOURCE"].map(normalise_label)
    bad_source = df["SOURCE"].ne("") & ~source.isin(settings.valid_sources)
    fail(
        "UNKNOWN_SOURCE",
        bad_source,
        "SOURCE",
        "SOURCE '" + df["SOURCE"] + "' is not a known channel",
    )
    correct(
        "CASE_NORMALISED",
        df["SOURCE"].ne("") & ~bad_source & df["SOURCE"].ne(source),
        "SOURCE",
        "'" + df["SOURCE"] + "' -> '" + source + "'",
    )

    # ---- sense checks ------------------------------------------------------------------
    fail(
        "MISSING_REQUIRED_VALUE",
        status.eq("CLOSED") & df["CLOSE_DT"].eq(""),
        "CLOSE_DT",
        "CLOSE_DT is required when STATUS is CLOSED",
    )
    fail(
        "CLOSE_BEFORE_REGISTERED",
        close.notna() & reg.notna() & (close < reg),
        "CLOSE_DT",
        "CLOSE_DT is earlier than REG_DT",
    )
    collector.add(
        "STATUS_DATE_CONFLICT",
        status.isin(["OPEN", "IN PROGRESS"]) & df["CLOSE_DT"].ne(""),
        "STATUS",
        "STATUS is open but CLOSE_DT is present",
    )
    res_before = resolved.notna() & reg.notna() & (resolved < reg)
    collector.add(
        "RESOLVED_BEFORE_REGISTERED",
        res_before,
        "RESOLVED_DT",
        "RESOLVED_DT is earlier than REG_DT",
    )
    reg_month = reg.dt.strftime("%Y-%m")
    month_mismatch = reg.notna() & reg_month.ne(month)
    collector.add(
        "FILE_MONTH_MISMATCH",
        month_mismatch,
        "REG_DT",
        "registered in " + reg_month.fillna("") + ", file month is " + month,
    )

    # ---- duplicates (never across TEST rows; conflicts are set aside) --------------------
    work = pd.DataFrame(
        {
            "comp_no": df["COMP_NO"],
            "identity": reg.astype(str) + "|" + cat_key.fillna("") + "|" + zone_key.fillna(""),
            "cat": cat_key,
        }
    )
    candidate = ~set_aside & work["cat"].ne("TEST")
    sub = work[candidate]
    group_size = sub.groupby("comp_no")["comp_no"].transform("size")
    identities = sub.groupby("comp_no")["identity"].transform("nunique")
    conflict = pd.Series(False, index=df.index)
    conflict.loc[sub.index] = (group_size > 1) & (identities > 1)
    fail(
        "CONFLICTING_DUPLICATE_ID",
        conflict,
        "COMP_NO",
        "COMP_NO shared by rows that disagree on registration time, category or zone",
    )

    candidate = ~set_aside & work["cat"].ne("TEST")
    sub = work[candidate]
    is_dup = pd.Series(False, index=df.index)
    dup_of = pd.Series(pd.NA, index=df.index, dtype="object")
    entry_count = pd.Series(1, index=df.index, dtype="int64")
    ids = df["source_row_number"].map(rid)
    first_id = ids[candidate].groupby(sub["comp_no"]).transform("first")
    is_dup.loc[sub.index] = sub["comp_no"].duplicated(keep="first")
    dup_of.loc[sub.index] = first_id.where(is_dup[sub.index])
    entry_count.loc[sub.index] = sub.groupby("comp_no")["comp_no"].transform("size")
    collector.add(
        "DUPLICATE_CHANNEL_ENTRY",
        is_dup,
        "COMP_NO",
        "duplicate of " + dup_of.fillna("").astype(str),
    )

    # ---- measure scope -------------------------------------------------------------------
    scope_by_cat = settings.category_scope_map
    scope = cat_key.map(scope_by_cat).fillna("IN_SCOPE")
    scope = scope.mask(is_dup & scope.eq("IN_SCOPE"), "EXCLUDED_DUPLICATE")
    collector.add("EXCLUDED_TEST_RECORD", cat_key.eq("TEST"), "COMP_TYPE", "TEST record")
    collector.add(
        "EXCLUDED_BILLING_COMPLAINT", cat_key.eq("BILLING"), "COMP_TYPE", "billing complaint"
    )

    # ---- file-level observations ------------------------------------------------------------
    file_warnings: list[str] = []
    file_issue_rows: list[dict[str, str]] = []

    def file_issue(code: str, detail: str) -> None:
        spec = rc.get(code)
        file_warnings.append(f"{code}: {detail}")
        file_issue_rows.append(
            {
                "issue_id": f"{month}|FILE|{code}",
                "row_id": None,
                "source_month": month,
                "source_file": fname,
                "source_row_number": None,
                "scope": "FILE",
                "reason_code": code,
                "severity": spec.severity.value,
                "effect": spec.effect.value,
                "field": "FILE",
                "detail": detail,
                "disposition": "FILE",
            }
        )

    hours = reg.dropna().dt.hour
    if len(hours) >= settings.peak_hour_min_rows:
        modal_hour = int(hours.mode().iloc[0])
        gap = min(
            (modal_hour - settings.expected_peak_hour) % 24,
            (settings.expected_peak_hour - modal_hour) % 24,
        )
        if gap > settings.peak_hour_tolerance:
            file_issue(
                "FILE_TIMESTAMP_ANOMALY",
                f"modal registration hour is {modal_hour:02d}:00, expected about "
                f"{settings.expected_peak_hour:02d}:00; timestamps NOT altered",
            )
    if raw.extra_columns:
        file_issue(
            "FILE_EXTRA_COLUMNS_IGNORED",
            f"{len(raw.extra_columns)} unrecognised column(s) dropped unread",
        )
    if raw.blank_lines_skipped:
        file_issue("FILE_BLANK_LINES_SKIPPED", f"{raw.blank_lines_skipped} blank line(s) skipped")

    # ---- assemble issues -------------------------------------------------------------------
    found = collector.frame()
    if not found.empty:
        found["row_id"] = ids.iloc[found["pos"]].to_numpy()
        found["source_row_number"] = df["source_row_number"].iloc[found["pos"]].to_numpy()
        found["source_month"], found["source_file"], found["scope"] = month, fname, "ROW"
        found["severity"] = found["reason_code"].map(lambda c: rc.get(c).severity.value)
        found["effect"] = found["reason_code"].map(lambda c: rc.get(c).effect.value)
        found["issue_id"] = found["row_id"] + "|" + found["reason_code"] + "|" + found["field"]
        found["disposition"] = np.where(
            set_aside.iloc[found["pos"]].to_numpy(), "SET_ASIDE", "LOADED"
        )
    issue_cols = [
        "issue_id",
        "row_id",
        "source_month",
        "source_file",
        "source_row_number",
        "scope",
        "reason_code",
        "severity",
        "effect",
        "field",
        "detail",
        "disposition",
    ]
    parts = [found.drop(columns=["pos"])] if not found.empty else []
    if file_issue_rows:
        parts.append(pd.DataFrame(file_issue_rows))
    # malformed rows (wrong field count) are set aside without ever being parsed
    malformed_q = base_quarantine(
        [
            (n, f"row has {count} fields, header has {len(raw.header)}")
            for n, count in raw.malformed_rows
        ],
        "INVALID_RECORD_STRUCTURE",
    )
    if not malformed_q.empty:
        parts.append(issues_from(malformed_q, "INVALID_RECORD_STRUCTURE", "ROW"))
    issues = (
        pd.concat(parts, ignore_index=True)[issue_cols]
        if parts
        else pd.DataFrame(columns=issue_cols)
    )
    issues = issues.drop_duplicates("issue_id")

    # ---- quarantine ---------------------------------------------------------------------------
    row_issues = issues[(issues["scope"] == "ROW") & (issues["disposition"] == "SET_ASIDE")]
    row_issues = row_issues[row_issues["effect"] == rc.Effect.SET_ASIDE.value]
    agg = row_issues.groupby("row_id").agg(
        reason_codes=("reason_code", lambda s: ";".join(sorted(set(s)))),
        reason_details=("detail", lambda s: " | ".join(dict.fromkeys(s))),
    )
    aside_df = df[set_aside].copy()
    aside_df["row_id"] = ids[set_aside]
    aside_df = aside_df.join(agg, on="row_id")
    quarantine = pd.DataFrame(
        {
            "row_id": aside_df["row_id"],
            "source_month": month,
            "source_file": fname,
            "source_row_number": aside_df["source_row_number"],
            "file_sha256": sha,
            "reason_codes": aside_df["reason_codes"],
            "reason_details": aside_df["reason_details"],
            "complaint_no": aside_df["COMP_NO"],
            "reg_dt_raw": aside_df["REG_DT"],
            "close_dt_raw": aside_df["CLOSE_DT"],
            "resolved_dt_raw": aside_df["RESOLVED_DT"],
            "category_raw": aside_df["COMP_TYPE"],
            "zone_raw": aside_df["ZONE"],
            "status_raw": aside_df["STATUS"],
            "source_raw": aside_df["SOURCE"],
            "locality_raw": aside_df["LOCALITY"],
        }
    )
    if not malformed_q.empty:
        quarantine = pd.concat([quarantine, malformed_q], ignore_index=True)
    quarantine = quarantine.sort_values("source_row_number").reset_index(drop=True)

    # ---- loaded rows ---------------------------------------------------------------------------
    keep = ~set_aside
    corrected = pd.Series(False, index=df.index)
    correction_text = pd.Series("", index=df.index, dtype="object")
    for label, mask in corrections.items():
        code = label.split(":")[0]
        corrected = corrected | mask
        correction_text = correction_text.mask(
            mask, correction_text + np.where(correction_text.eq(""), "", ";") + code
        )
    loaded = pd.DataFrame(
        {
            "row_id": ids,
            "complaint_no": df["COMP_NO"],
            "source_month": month,
            "source_file": fname,
            "source_row_number": df["source_row_number"],
            "file_sha256": sha,
            "registered_at": reg,
            "closed_at": close,
            "resolved_at": resolved,
            "registered_date": reg.dt.normalize(),
            "registration_month": reg.dt.to_period("M").dt.to_timestamp(),
            "category_raw": df["COMP_TYPE"],
            "category_key": cat_key,
            "zone_raw": df["ZONE"],
            "zone_key": zone_key,
            "status_raw": df["STATUS"],
            "status": status,
            "source_channel": source,
            "locality_raw": df["LOCALITY"],
            "locality_key": locality_key(df["LOCALITY"]),
            "disposition": np.where(corrected, "LOADED_CORRECTED", "LOADED"),
            "corrections": correction_text,
            "measure_scope": scope,
            "is_duplicate": is_dup,
            "duplicate_of_row_id": dup_of,
            "duplicate_entry_count": entry_count,
            "resolved_before_registered": res_before,
            "file_month_mismatch": month_mismatch,
            "incident_id": pd.Series(pd.NA, index=df.index, dtype="object"),
        }
    )[keep].reset_index(drop=True)
    loaded["registered_date"] = loaded["registered_date"].dt.date
    loaded["registration_month"] = loaded["registration_month"].dt.date

    if len(loaded):
        try:
            build_loaded_schema(settings).validate(loaded, lazy=True)
        except pa.errors.SchemaErrors as exc:
            raise ContractViolation(
                f"Loaded rows break the output contract:\n{exc.failure_cases.head(10)}"
            ) from exc

    result = CheckResult(
        loaded=loaded,
        quarantine=quarantine,
        issues=issues,
        rows_read=raw.rows_read,
        file_warnings=file_warnings,
    )
    if not result.accounting_ok or n_total + len(raw.malformed_rows) != raw.rows_read:
        raise AccountingError(
            f"{fname}: rows read {raw.rows_read} != loaded {result.rows_loaded} + set aside {result.rows_set_aside}"
        )
    return result
