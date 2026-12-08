# Validation reason codes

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

| Code | Effect | Severity | Description | Validation rule | Suggested action | Origin |
|---|---|---|---|---|---|---|
| `MISSING_REQUIRED_VALUE` | SET_ASIDE | ERROR | A required field is blank. | COMP_NO, REG_DT, COMP_TYPE, STATUS and SOURCE must be non-blank; CLOSE_DT is required when STATUS is CLOSED. | Ask the data owner to supply the value; reload the corrected month. | BRD R4/R5 |
| `INVALID_DATE_FORMAT` | SET_ASIDE | ERROR | A date field is not in any recognised format. | REG_DT, CLOSE_DT and RESOLVED_DT must match one configured format when non-blank. | Confirm the format with the client; add it to config if legitimate. | BRD R4/R5 |
| `CLOSE_BEFORE_REGISTERED` | SET_ASIDE | ERROR | Closing time is earlier than registration time. | CLOSE_DT must not be earlier than REG_DT. | Client to confirm the correct timestamps. | BRD R4/R5 |
| `UNKNOWN_COMPLAINT_CATEGORY` | SET_ASIDE | ERROR | COMP_TYPE matches no configured category or spelling variant. | Normalised COMP_TYPE must map to a configured category. | Client to confirm the category; add the spelling variant to config if valid. | BRD R4/R5 |
| `UNKNOWN_ZONE` | SET_ASIDE | ERROR | ZONE is non-blank but matches no configured zone. | Normalised ZONE must be a configured zone. Blank ZONE is NOT an error. | Client to confirm the zone list. | BRD R4/R5 |
| `INVALID_STATUS` | SET_ASIDE | ERROR | STATUS is not a recognised value. | Upper-cased STATUS must be one of the configured statuses. | Client to confirm the status list. | BRD R4/R5 |
| `UNKNOWN_SOURCE` | SET_ASIDE | ERROR | SOURCE (channel) is not a recognised value. | Upper-cased SOURCE must be one of the configured channels. | Client to confirm the channel list. | PROPOSED |
| `INVALID_RECORD_STRUCTURE` | SET_ASIDE | ERROR | Row or file structure is unusable. | Row must have the same number of fields as the header; COMP_NO must match the configured pattern; the header must contain all required columns. | Inspect the source export; re-export if the file is truncated. | BRD R4/R5 |
| `CONFLICTING_DUPLICATE_ID` | SET_ASIDE | ERROR | Rows share a COMP_NO but disagree on registration time, category or zone, so they cannot be treated as one complaint. | Non-TEST rows with the same COMP_NO must agree on REG_DT, category and zone. | Client to confirm the authoritative identifier and which row is correct. | PROPOSED |
| `CATEGORY_VARIANT_MAPPED` | CORRECTED | INFO | A spelling variant of a category was mapped to its canonical name. | Normalised COMP_TYPE matched a configured alias. | None; confirm the alias list with the client. | BRD s8 |
| `ZONE_FORMAT_NORMALISED` | CORRECTED | INFO | A zone written in a short or irregular form was normalised (e.g. Z-04 -> ZONE 4). | ZONE matched the zone pattern after normalisation and differs from the raw text. | None. | BRD s8 |
| `ZONE_BLANK_UNALLOCATED` | CORRECTED | INFO | Blank ZONE reported under Unallocated. | Blank ZONE becomes UNALLOCATED; the row is kept. | Client to advise how non-consumer zones should be assigned (open point 4). | BRD s11 rule 5 |
| `CASE_NORMALISED` | CORRECTED | INFO | Letter case of STATUS or SOURCE was normalised to upper case. | Raw value differs from its upper-cased form. | None. | BRD s8 |
| `STATUS_DATE_CONFLICT` | FLAGGED | WARNING | STATUS says the complaint is still open but CLOSE_DT is present. | STATUS in (OPEN, IN PROGRESS) and CLOSE_DT non-blank. | Client to confirm which field is authoritative. | PROPOSED |
| `RESOLVED_BEFORE_REGISTERED` | FLAGGED | WARNING | RESOLVED_DT is earlier than REG_DT. | RESOLVED_DT < REG_DT. Not set aside because the clock-ending event is undecided (open point 1). | Client to explain how RESOLVED_DT is populated. | PROPOSED |
| `FILE_MONTH_MISMATCH` | FLAGGED | WARNING | REG_DT falls in a different month from the file name. | Month of REG_DT != month in file name. The complaint belongs to the month it was registered (BRD s11 rule 1). | Client to explain (open point 6). | BRD s11 rule 1 |
| `EXCLUDED_TEST_RECORD` | EXCLUDED | INFO | Row is a TEST record, not a complaint. | Category is TEST. Kept for audit, excluded from all measures. | None. | BRD s11 rule 6 |
| `EXCLUDED_BILLING_COMPLAINT` | EXCLUDED | INFO | Row is a billing complaint, out of scope. | Category is BILLING. Kept for audit, excluded from all measures. | None. | BRD s5.2, s11 rule 4 |
| `DUPLICATE_CHANNEL_ENTRY` | EXCLUDED | INFO | Same complaint logged more than once (e.g. two channels). | Non-TEST rows with the same COMP_NO and agreeing identity fields; the first row in the file is the canonical one, later rows are linked to it. | Client to confirm the authoritative identifier. | BRD s11 rule 7 |
| `FILE_TIMESTAMP_ANOMALY` | FILE | WARNING | Registration times in the file peak at an unexpected hour, suggesting a systematic time shift. | Modal REG_DT hour differs from the expected batch hour by more than the tolerance. Data is NOT altered. | Client to explain before analysis (open point 6). | BRD open point 6 |
| `FILE_EXTRA_COLUMNS_IGNORED` | FILE | WARNING | File has columns that the pipeline does not recognise. | Header contains columns outside the configured and PII lists. They are dropped unread (they could hold personal data). | Confirm the export layout. | PROPOSED |
| `FILE_BLANK_LINES_SKIPPED` | FILE | WARNING | Entirely blank lines were skipped and not counted as rows. | A record with no non-blank cell is not a data row. | None. | PROPOSED |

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
