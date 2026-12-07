"""Regenerate docs/validation_reason_codes.md from the reason-code catalogue.

Usage: python scripts/generate_reason_code_doc.py
"""

from pathlib import Path

from civicpulse.validation import reason_codes as rc

HEAD = """# Validation reason codes

> **Status: PROPOSED.** These are technical codes designed by the project team to make every
> row's disposition traceable (BRD R4-R6). They are **not client-approved business decisions**.
> Which findings should cause a row to be set aside, corrected or merely flagged is subject to
> client confirmation (see `client_questions.md`, section C, and `decision_log.md`).
> This table is generated from `src/civicpulse/validation/reason_codes.py` (the single source of
> truth) by `scripts/generate_reason_code_doc.py`; a unit test fails if the two drift apart.

## How dispositions work

Every source row ends in exactly one disposition, and **rows read = rows loaded + rows set aside**
for every file (BRD R6, acceptance criterion 1).

| Disposition | Meaning |
|---|---|
| `LOADED` | Valid; loaded unchanged. |
| `LOADED_CORRECTED` | Valid; loaded after a rule-based, documented correction (raw text is kept alongside). |
| `SET_ASIDE` | Quarantined with one or more reason codes; not loaded; never silently dropped. |

Loaded rows also carry a `measure_scope`: `IN_SCOPE`, `EXCLUDED_TEST`, `EXCLUDED_BILLING` or
`EXCLUDED_DUPLICATE`. TEST, billing and duplicate-channel rows are therefore **kept and traceable**
but excluded from business measures (BRD s11 rules 4, 6 and 7). Measures must filter on
`measure_scope = 'IN_SCOPE'`.

**Effects:** `SET_ASIDE` (quarantined), `CORRECTED` (loaded, value normalised), `FLAGGED` (loaded
unchanged, warning recorded), `EXCLUDED` (loaded, left out of measures), `FILE` (file-level
observation recorded in `load_audit.warnings`).

## Catalogue

"""

TAIL = """

## Notes on specific design choices

* **RESOLVED_BEFORE_REGISTERED is a flag, not a set-aside.** In the files received it affects the
  large majority of rows that have a RESOLVED_DT, so quarantining them would discard most of the
  data and pre-judge open point 1 (which timestamp ends the clock). It is surfaced for the client.
* **TEST rows sharing a COMP_NO with a real complaint are not duplicates.** TEST rows are
  classified first and are never merged with real complaints.
* **Duplicate identity** is: same COMP_NO *and* same registration time, category and zone. Rows
  with the same COMP_NO that disagree on those fields are `CONFLICTING_DUPLICATE_ID` and are set
  aside for client review, never merged by guesswork.
* **The canonical row** of a duplicate group is the first row in the file (a proposed,
  deterministic choice; it does not affect counts).
* **Blank ZONE is not an error.** It becomes `UNALLOCATED` (BRD s11 rule 5).
"""

if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "docs" / "validation_reason_codes.md"
    target.write_text(HEAD + rc.to_markdown() + TAIL, encoding="utf-8")
    print(f"wrote {target}")
