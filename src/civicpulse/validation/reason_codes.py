"""Catalogue of row-check and file-check reason codes.

IMPORTANT: these are PROPOSED technical codes. They are not client-approved business
decisions (see docs/validation_reason_codes.md and docs/decision_log.md).

Each code has an *effect* that determines the disposition of the affected row:

* ``SET_ASIDE``  - the row is quarantined and not loaded.
* ``CORRECTED``  - the row is loaded; a documented, rule-based change was applied.
* ``FLAGGED``    - the row is loaded unchanged; a warning is recorded.
* ``EXCLUDED``   - the row is loaded and traceable but excluded from business measures.
* ``FILE``       - a file-level observation recorded in the load audit.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Severity(StrEnum):
    """How serious a finding is."""

    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class Effect(StrEnum):
    """What a code does to a row's disposition."""

    SET_ASIDE = "SET_ASIDE"
    CORRECTED = "CORRECTED"
    FLAGGED = "FLAGGED"
    EXCLUDED = "EXCLUDED"
    FILE = "FILE"


@dataclass(frozen=True)
class ReasonCode:
    """One entry in the reason-code catalogue."""

    code: str
    description: str
    severity: Severity
    effect: Effect
    rule: str
    suggested_action: str
    origin: str  # BRD reference or "PROPOSED"


def _rc(*args: str | Severity | Effect) -> ReasonCode:
    return ReasonCode(*args)  # type: ignore[arg-type]


_E, _W, _I = Severity.ERROR, Severity.WARNING, Severity.INFO
_CATALOGUE: tuple[ReasonCode, ...] = (
    # ---- rows set aside ---------------------------------------------------------------
    _rc(
        "MISSING_REQUIRED_VALUE",
        "A required field is blank.",
        _E,
        Effect.SET_ASIDE,
        "COMP_NO, REG_DT, COMP_TYPE, STATUS and SOURCE must be non-blank; CLOSE_DT is "
        "required when STATUS is CLOSED.",
        "Ask the data owner to supply the value; reload the corrected month.",
        "BRD R4/R5",
    ),
    _rc(
        "INVALID_DATE_FORMAT",
        "A date field is not in any recognised format.",
        _E,
        Effect.SET_ASIDE,
        "REG_DT, CLOSE_DT and RESOLVED_DT must match one configured format when non-blank.",
        "Confirm the format with the client; add it to config if legitimate.",
        "BRD R4/R5",
    ),
    _rc(
        "CLOSE_BEFORE_REGISTERED",
        "Closing time is earlier than registration time.",
        _E,
        Effect.SET_ASIDE,
        "CLOSE_DT must not be earlier than REG_DT.",
        "Client to confirm the correct timestamps.",
        "BRD R4/R5",
    ),
    _rc(
        "UNKNOWN_COMPLAINT_CATEGORY",
        "COMP_TYPE matches no configured category or spelling variant.",
        _E,
        Effect.SET_ASIDE,
        "Normalised COMP_TYPE must map to a configured category.",
        "Client to confirm the category; add the spelling variant to config if valid.",
        "BRD R4/R5",
    ),
    _rc(
        "UNKNOWN_ZONE",
        "ZONE is non-blank but matches no configured zone.",
        _E,
        Effect.SET_ASIDE,
        "Normalised ZONE must be a configured zone. Blank ZONE is NOT an error.",
        "Client to confirm the zone list.",
        "BRD R4/R5",
    ),
    _rc(
        "INVALID_STATUS",
        "STATUS is not a recognised value.",
        _E,
        Effect.SET_ASIDE,
        "Upper-cased STATUS must be one of the configured statuses.",
        "Client to confirm the status list.",
        "BRD R4/R5",
    ),
    _rc(
        "UNKNOWN_SOURCE",
        "SOURCE (channel) is not a recognised value.",
        _E,
        Effect.SET_ASIDE,
        "Upper-cased SOURCE must be one of the configured channels.",
        "Client to confirm the channel list.",
        "PROPOSED",
    ),
    _rc(
        "INVALID_RECORD_STRUCTURE",
        "Row or file structure is unusable.",
        _E,
        Effect.SET_ASIDE,
        "Row must have the same number of fields as the header; COMP_NO must match the "
        "configured pattern; the header must contain all required columns.",
        "Inspect the source export; re-export if the file is truncated.",
        "BRD R4/R5",
    ),
    _rc(
        "CONFLICTING_DUPLICATE_ID",
        "Rows share a COMP_NO but disagree on registration time, "
        "category or zone, so they cannot be treated as one complaint.",
        _E,
        Effect.SET_ASIDE,
        "Non-TEST rows with the same COMP_NO must agree on REG_DT, category and zone.",
        "Client to confirm the authoritative identifier and which row is correct.",
        "PROPOSED",
    ),
    # ---- loaded with a documented correction -------------------------------------------
    _rc(
        "CATEGORY_VARIANT_MAPPED",
        "A spelling variant of a category was mapped to its canonical name.",
        _I,
        Effect.CORRECTED,
        "Normalised COMP_TYPE matched a configured alias.",
        "None; confirm the alias list with the client.",
        "BRD s8",
    ),
    _rc(
        "ZONE_FORMAT_NORMALISED",
        "A zone written in a short or irregular form was normalised (e.g. Z-04 -> ZONE 4).",
        _I,
        Effect.CORRECTED,
        "ZONE matched the zone pattern after normalisation and differs from the raw text.",
        "None.",
        "BRD s8",
    ),
    _rc(
        "ZONE_BLANK_UNALLOCATED",
        "Blank ZONE reported under Unallocated.",
        _I,
        Effect.CORRECTED,
        "Blank ZONE becomes UNALLOCATED; the row is kept.",
        "Client to advise how non-consumer zones should be assigned (open point 4).",
        "BRD s11 rule 5",
    ),
    _rc(
        "CASE_NORMALISED",
        "Letter case of STATUS or SOURCE was normalised to upper case.",
        _I,
        Effect.CORRECTED,
        "Raw value differs from its upper-cased form.",
        "None.",
        "BRD s8",
    ),
    # ---- loaded and flagged ------------------------------------------------------------
    _rc(
        "STATUS_DATE_CONFLICT",
        "STATUS says the complaint is still open but CLOSE_DT is present.",
        _W,
        Effect.FLAGGED,
        "STATUS in (OPEN, IN PROGRESS) and CLOSE_DT non-blank.",
        "Client to confirm which field is authoritative.",
        "PROPOSED",
    ),
    _rc(
        "RESOLVED_BEFORE_REGISTERED",
        "RESOLVED_DT is earlier than REG_DT.",
        _W,
        Effect.FLAGGED,
        "RESOLVED_DT < REG_DT. Not set aside because the clock-ending event is undecided "
        "(open point 1).",
        "Client to explain how RESOLVED_DT is populated.",
        "PROPOSED",
    ),
    _rc(
        "FILE_MONTH_MISMATCH",
        "REG_DT falls in a different month from the file name.",
        _W,
        Effect.FLAGGED,
        "Month of REG_DT != month in file name. The complaint belongs to the "
        "month it was registered (BRD s11 rule 1).",
        "Client to explain (open point 6).",
        "BRD s11 rule 1",
    ),
    # ---- loaded, excluded from measures -------------------------------------------------
    _rc(
        "EXCLUDED_TEST_RECORD",
        "Row is a TEST record, not a complaint.",
        _I,
        Effect.EXCLUDED,
        "Category is TEST. Kept for audit, excluded from all measures.",
        "None.",
        "BRD s11 rule 6",
    ),
    _rc(
        "EXCLUDED_BILLING_COMPLAINT",
        "Row is a billing complaint, out of scope.",
        _I,
        Effect.EXCLUDED,
        "Category is BILLING. Kept for audit, excluded from all measures.",
        "None.",
        "BRD s5.2, s11 rule 4",
    ),
    _rc(
        "DUPLICATE_CHANNEL_ENTRY",
        "Same complaint logged more than once (e.g. two channels).",
        _I,
        Effect.EXCLUDED,
        "Non-TEST rows with the same COMP_NO and agreeing identity fields; the "
        "first row in the file is the canonical one, later rows are linked to it.",
        "Client to confirm the authoritative identifier.",
        "BRD s11 rule 7",
    ),
    # ---- file-level --------------------------------------------------------------------
    _rc(
        "FILE_TIMESTAMP_ANOMALY",
        "Registration times in the file peak at an unexpected hour, "
        "suggesting a systematic time shift.",
        _W,
        Effect.FILE,
        "Modal REG_DT hour differs from "
        "the expected batch hour by more than the tolerance. Data is NOT altered.",
        "Client to explain before analysis (open point 6).",
        "BRD open point 6",
    ),
    _rc(
        "FILE_EXTRA_COLUMNS_IGNORED",
        "File has columns that the pipeline does not recognise.",
        _W,
        Effect.FILE,
        "Header contains columns outside the configured and PII lists. They "
        "are dropped unread (they could hold personal data).",
        "Confirm the export layout.",
        "PROPOSED",
    ),
    _rc(
        "FILE_BLANK_LINES_SKIPPED",
        "Entirely blank lines were skipped and not counted as rows.",
        _W,
        Effect.FILE,
        "A record with no non-blank cell is not a data row.",
        "None.",
        "PROPOSED",
    ),
)

CATALOGUE: dict[str, ReasonCode] = {rc.code: rc for rc in _CATALOGUE}


def get(code: str) -> ReasonCode:
    """Return the catalogue entry for ``code`` (raises ``KeyError`` for unknown codes)."""
    return CATALOGUE[code]


def codes_with_effect(effect: Effect) -> tuple[str, ...]:
    """All reason codes that have the given effect."""
    return tuple(rc.code for rc in _CATALOGUE if rc.effect is effect)


def to_markdown() -> str:
    """Render the catalogue as the body of docs/validation_reason_codes.md."""
    lines = [
        "| Code | Effect | Severity | Description | Validation rule | Suggested action | Origin |",
        "|---|---|---|---|---|---|---|",
    ]
    for rc in _CATALOGUE:
        lines.append(
            f"| `{rc.code}` | {rc.effect} | {rc.severity} | {rc.description} | {rc.rule} "
            f"| {rc.suggested_action} | {rc.origin} |"
        )
    return "\n".join(lines)
