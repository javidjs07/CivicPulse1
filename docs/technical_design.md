# CivicPulse technical design (Release 1.0)

| | |
|---|---|
| **Document status** | DRAFT for mentor and client review. Version 0.1 |
| **Project** | CivicPulse, Service Analytics Platform for Kshipra Jal Seva Limited (KJSL), Ujjain |
| **Based on** | BRD LV/DEL/BRD/2026-121 v1.0 (24 Nov 2026) |
| **Scope of this version** | Week 1 foundation: ingestion, validation, warehouse, pipeline. Measures, dashboard and findings are designed at outline level only. |

**Labels used in this document**

* **[CONFIRMED]** stated in the BRD or by the client.
* **[PROPOSED]** a design decision by the project team, awaiting review. Not a client decision.
* **[OPEN]** an unresolved client question; no value is assumed. See section 15.
* **[IMPLEMENTED]** exists in the repository and is covered by automated tests.

---

## 1. Project overview

KJSL supplies water and runs the sewer network for Ujjain (about 1.1 lakh connections, 12 zones).
Complaints from four channels land in one register. Today management receives a hand-built Excel
status report a week late, and two regulator returns have been queried because figures did not match
internal reports **[CONFIRMED, BRD s2]**.

**Business question** **[CONFIRMED, BRD s4]:** *Which zones miss the leak repair target most often,
and is it getting better or worse over the twelve months (Nov 2025 to Oct 2026)?*

Release 1.0 turns twelve monthly register exports (31,845 rows) into reliable, auditable measures,
a dashboard and a findings report. Forecasting is out of scope until Release 2.0 **[CONFIRMED]**.

**Design principles** (Annexure A of the BRD, plus the team's own):

1. One command rebuilds everything from the raw files **[CONFIRMED, A.2]**.
2. Raw files are never edited; every correction is a rule in code with a reason **[CONFIRMED]**.
3. Nothing is silently deleted or silently corrected **[CONFIRMED, R5]**.
4. Every row has a traceable disposition; rows read = rows loaded + rows set aside **[CONFIRMED, R6]**.
5. Personal data never leaves the raw files **[CONFIRMED, A.3]**.
6. No metric is computed on an undecided definition **[PROPOSED]**.

## 2. System architecture

```mermaid
flowchart TD
    A["Raw CSV files<br/>12 monthly exports + targets file<br/>(read-only, never modified)"] --> B["Python ingestion<br/>encoding / delimiter detection, SHA-256,<br/>PII columns dropped at the boundary"]
    B --> C{"Validation<br/>Pandas rules + Pandera contract<br/>reason codes [PROPOSED]"}
    C -->|valid or corrected| D["Valid records<br/>LOADED / LOADED_CORRECTED<br/>+ measure_scope flag"]
    C -->|fails a rule| E["Quarantined records<br/>SET_ASIDE + reason code<br/>(never dropped)"]
    D --> F["Pandas transformations<br/>normalise category / zone / status,<br/>link duplicates, derive keys"]
    F --> G[("Parquet storage<br/>data/processed/complaints, quarantine, issues")]
    E --> G
    G --> H[("DuckDB warehouse<br/>dims, facts, load_audit,<br/>data_quality_issues")]
    H --> I["SQL analytical measures<br/>daily table now; SLA measures<br/>after client decisions [OPEN]"]
    I --> J["Streamlit dashboard<br/>(future, Week 3+)"]
    I --> K["Management report and<br/>regulator return (future)"]
    B -. run log .-> L[("load_audit<br/>rows read / loaded / set aside,<br/>duration, timestamp")]
    C -. findings .-> M[("data_quality_issues<br/>+ monthly quality note")]
```

**Technology** **[CONFIRMED, A.1]:** Python 3.11+, pandas, DuckDB over Parquet, pandera, Streamlit, Docker,
GitHub Actions. **[PROPOSED]** additions: PyYAML (configuration), PyArrow (Parquet), pytest and Ruff
(quality). No machine-learning libraries.

**Package layout [IMPLEMENTED]**

| Module | Responsibility |
|---|---|
| `config.py`, `config/settings.yaml` | Typed settings; categories, zones, formats, business rules and their status. |
| `ingestion/loader.py` | Discover files, hash, decode, read, drop personal data, count every row. |
| `validation/checks.py`, `reason_codes.py` | Row checks, corrections, deduplication, quarantine, Pandera contract. |
| `warehouse/database.py`, `sql/*.sql` | Schema, dimension seeding, transactional month replacement, daily table. |
| `pipeline/runner.py`, `quality_note.py` | Orchestration, Parquet staging, audit, monthly quality note. |
| `cli.py` | `run`, `validate`, `inspect`, `init-db` with meaningful exit codes. |

## 3. Data ingestion workflow [IMPLEMENTED]

1. **Discover.** Non-recursive scan of the input folder for files ending `YYYY_MM.csv`; month is taken
   from the name. Files can arrive in any order **[CONFIRMED, R1]**. Two files for one month raise an error
   (the operator must supply only the intended file). The targets file is read separately.
2. **Fingerprint.** SHA-256 of the file. If the same month was loaded successfully with the same hash,
   the file is **skipped** (unless `--force`). A different hash means a corrected file, which is
   **reprocessed** and replaces that month **[CONFIRMED, R2]**.
3. **Decode.** UTF-16 if a BOM is present, otherwise UTF-8 (with or without BOM), then cp1252, then
   latin-1. Delimiter chosen from comma, semicolon, tab, pipe by frequency in the header.
4. **Parse structure.** Header normalised (case, spaces, BOM). Missing required columns reject the
   file; **all of its rows are still counted and quarantined** so accounting holds. Rows whose field count differs from the
   header are quarantined as `INVALID_RECORD_STRUCTURE`. Wholly blank lines are skipped and reported, not counted as rows.
5. **Drop personal data.** CONSUMER and MOBILE (and any unrecognised column, which might hold personal data) are never copied
   into the working frame.
6. **Record** file name, hash, size, encoding, delimiter, rows read, started/finished time (UTC), duration.

Real-file observations: all twelve files share one layout, but September's timestamps look
shifted (section 5), and the BRD says it must be investigated before transformation.

## 4. Data validation workflow [IMPLEMENTED]

Checks are vectorised in pandas and recorded as findings (`data_quality_issues`). Pandera validates:
(a) the loader's output contract, and (b) the loaded rows' output contract (allowed values, keys,
`closed_at >= registered_at`, TEST/billing never `IN_SCOPE`). A Pandera failure means a pipeline bug and stops the file.

| Step | Rule | Effect |
|---|---|---|
| 1 | Required values present (COMP_NO, REG_DT, COMP_TYPE, STATUS, SOURCE; CLOSE_DT when CLOSED) | Set aside `MISSING_REQUIRED_VALUE` |
| 2 | COMP_NO matches `^KJ\d{6}$` | Set aside `INVALID_RECORD_STRUCTURE` |
| 3 | Dates parse in one of three observed formats | Set aside `INVALID_DATE_FORMAT` |
| 4 | Category maps to a known category | Set aside `UNKNOWN_COMPLAINT_CATEGORY` |
| 5 | Zone normalises to a known zone (blank allowed) | Set aside `UNKNOWN_ZONE` |
| 6 | Status and channel in allowed lists | Set aside `INVALID_STATUS`, `UNKNOWN_SOURCE` |
| 7 | CLOSE_DT is not before REG_DT | Set aside `CLOSE_BEFORE_REGISTERED` |
| 8 | Duplicate COMP_NO rows agree on identity | Set aside `CONFLICTING_DUPLICATE_ID` |
| 9 | Flags: open status with close date, resolved before registered, month mismatch | Loaded + flagged |
| 10 | File-level: modal registration hour, extra columns, blank lines | Warning in `load_audit` |

The full catalogue (code, description, severity, rule, suggested action) is in
[validation_reason_codes.md](validation_reason_codes.md). **All codes are [PROPOSED].**

## 5. Data cleaning strategy [IMPLEMENTED, PROPOSED rules]

Cleaning is limited to **rule-based normalisation that keeps the raw text**. Each change has a reason code.

| Field | Rule | Reason code |
|---|---|---|
| COMP_TYPE | Upper-case, collapse spaces, drop trailing full stop, look up in configured alias list. Raw kept in `category_raw`. | `CATEGORY_VARIANT_MAPPED` |
| ZONE | `Z-04`, `ZONE-4`, `Zone 4` become `ZONE 4`; 7A/7B preserved; blank becomes `UNALLOCATED` **[CONFIRMED, s11 rule 5]**. | `ZONE_FORMAT_NORMALISED`, `ZONE_BLANK_UNALLOCATED` |
| STATUS, SOURCE | Upper-case. | `CASE_NORMALISED` |
| Dates | Strict parsing of three formats. Never guessed, never time-shifted. | none (parsing, not correction) |
| LOCALITY | Raw kept; derived `locality_key` (case-folded, no spaces/punctuation). | none |

**What we deliberately do not clean**

* **September 2026 timestamps.** The modal registration hour is 03:00 in September against about 09:00 in every other month
  (BRD s3 describes a 9 am batch), pointing to a shift of roughly six hours, and four rows registered on 31 August are in the
  September file. The pipeline raises `FILE_TIMESTAMP_ANOMALY` and `FILE_MONTH_MISMATCH` and changes **nothing**. A fix needs the client's explanation (question E11).
* **RESOLVED_DT.** In every file where it appears, it is exactly CLOSE_DT minus 72 hours, so it precedes registration on most rows.
  It is kept, flagged `RESOLVED_BEFORE_REGISTERED`, and unused by measures (question E2).
* **Zone 7 vs 7A/7B.** Kept as received; `dim_zones.reporting_zone_key` provides a **[PROPOSED]** roll-up (question E15).

## 6. Deduplication strategy [IMPLEMENTED, PROPOSED]

The BRD says the same complaint logged via two channels is **one complaint** **[CONFIRMED, s11 rule 7]**. We therefore never treat a repeated COMP_NO as invalid.

1. **Classify TEST first.** TEST rows are never in a duplicate group. In the files received, many TEST rows reuse a real complaint's COMP_NO;
   merging them would corrupt real complaints.
2. **Group** remaining valid rows by COMP_NO within the file.
3. **Same identity** (same registration time, category and zone): keep **all** rows; the first row in the file is canonical;
   later rows get `is_duplicate = TRUE`, `duplicate_of_row_id`, `measure_scope = EXCLUDED_DUPLICATE`.
   `duplicate_entry_count` records group size. Channels stay visible in `source_channel`.
4. **Different identity:** the rows cannot be one complaint. All rows in the group are set aside as `CONFLICTING_DUPLICATE_ID` for client review.
5. Measures count `measure_scope = 'IN_SCOPE'`, so each complaint counts once.

Limitation: duplicates across different monthly files are not yet detected (none were seen). Authoritative ID: question E12.

## 7. Proposed DuckDB database schema [IMPLEMENTED, PROPOSED]

Schema: `sql/schema.sql`. Column-level documentation (types, nullability, keys, foreign keys) is generated from the live schema in
[data_dictionary.md](data_dictionary.md). Types: `VARCHAR` identifiers/categories, `TIMESTAMP` date-times (stored as UTC for audit times), `DATE`, `INTEGER` counts, `BOOLEAN` flags, `DOUBLE` durations.

| Table | Purpose | Grain / primary key |
|---|---|---|
| `fact_complaints` | Loaded source rows (incl. TEST, billing, duplicates, flagged by `measure_scope`) | `row_id` |
| `dim_categories` | Categories, target hours, clock type, billing/test flags | `category_key` |
| `dim_zones` | Zones incl. `UNALLOCATED`; 7A/7B roll-up | `zone_key` |
| `dim_calendar` | Dates, working-day flag, holiday flag (NULL until supplied) | `date_key` |
| `fact_daily_complaints` | Opened / closed / open-at-end-of-day by day, category, zone (R9) | `(date_key, category_key, zone_key)` |
| `fact_incidents` | Grouped complaints; **schema only** until incident rules are agreed | `incident_id` |
| `load_audit` | Run log (R3) | `(run_id, source_file)` |
| `data_quality_issues` | Every finding with reason code (R4, R7) | `issue_id` |
| `quarantined_rows` | **Ninth table, proposed addition**: set-aside rows without personal data (R5) | `row_id` |

**Parquet.** Per-month Parquet files in `data/processed/{complaints,quarantine,issues}/` are the portable copy; they are written
to `data/staging/` and moved into place atomically. DuckDB tables are loaded from the same frames.

**Optimisation.** PK indexes only; no secondary indexes at this scale (about 32 thousand rows). Zone-map pruning by registration order;
the pre-aggregated daily table serves dashboard filters (R27).

## 8. Table relationships

```mermaid
erDiagram
    dim_categories ||--o{ fact_complaints : category_key
    dim_zones ||--o{ fact_complaints : zone_key
    dim_calendar ||--o{ fact_complaints : registered_date
    fact_incidents |o--o{ fact_complaints : incident_id
    dim_categories ||--o{ fact_daily_complaints : category_key
    dim_zones ||--o{ fact_daily_complaints : zone_key
    dim_calendar ||--o{ fact_daily_complaints : date_key
    dim_categories ||--o{ fact_incidents : category_key
    dim_zones ||--o{ fact_incidents : zone_key
    load_audit ||--o{ fact_complaints : "load_run_id (logical)"
    fact_complaints ||--o{ data_quality_issues : "row_id (logical)"
```

Foreign keys are enforced by DuckDB where drawn as physical; `load_run_id` and issue-to-row links are logical because issues also
reference rows that were set aside and are not in `fact_complaints`. A test proves a bad key rolls back the whole month.

## 9. Row-check reason codes [PROPOSED]

Seven codes were proposed in the brief; the implementation adds `UNKNOWN_SOURCE`, `CONFLICTING_DUPLICATE_ID`, four
correction codes, three flag codes, three exclusion codes and three file-level codes. Full table: [validation_reason_codes.md](validation_reason_codes.md).
Every source row ends in `LOADED`, `LOADED_CORRECTED` or `SET_ASIDE`; loaded rows also carry a measure scope, which gives the four outcomes the brief asks for
(valid / valid with correction / set aside / excluded from measures).

## 10. Data lineage and audit logging [IMPLEMENTED]

* **Row lineage.** `row_id = <month>-<source row number>`; each row carries `source_file`, `source_row_number`, `file_sha256`,
  `load_run_id`. Any figure can be traced to a raw-file line.
* **Run log (`load_audit`).** Per file per run: file, hash, size, encoding, delimiter, status
  (`SUCCESS`, `SKIPPED_ALREADY_LOADED`, `REJECTED`, `FAILED`), reprocess flag, rows read / loaded / loaded-corrected / set aside /
  excluded from measures, `accounting_ok`, warnings, started and finished time (UTC), duration, pipeline version. Append-only **[CONFIRMED, R3]**.
* **Quality note.** `reports/data_quality_<month>.md`: counts by reason code with example row ids **[CONFIRMED, R7: should-have]**.
* **Accounting invariant.** Enforced in code (`AccountingError`) and by tests; the run summary prints `read = loaded + set aside`.

## 11. Privacy and security

* **Public repository [CONFIRMED by brief].** No client files, personal data, secrets or `.env` are committed. `.gitignore` excludes
  `data/`, `reports/`, `*.csv` (except synthetic fixtures), `*.parquet`, `*.duckdb`, `*.zip`, `*.pdf`, `.env`; a CI step fails if such files are tracked.
* **Personal data [CONFIRMED, A.3].** CONSUMER and MOBILE are dropped when the file is read, before validation, logging, Parquet or DuckDB.
  Phone numbers are not hashed (a 10-digit space is easily reversed). Quarantine and logs contain only non-personal fields and row ids.
  Tests scan Parquet, database tables, reports, logs and CLI output for planted synthetic personal data.
* **LOCALITY** is free text and might contain personal details; its display in reports is an open question (E24).
* **Docker.** Non-root user; no data or secrets in the image; data mounted at run time.
* **Confidential BRD.** The BRD is marked confidential to the project team; documents here paraphrase requirements and do not reproduce it. The mentor should confirm that publishing these documents is permitted.

## 12. Error handling

| Situation | Behaviour | Exit code |
|---|---|---|
| Missing or invalid config | Clear message | 3 |
| No files / ambiguous files / missing folder | Message with hint to the demo data | 4 |
| Rejected file, accounting or contract failure | Other months still load; run ends with failure | 5 |
| Database error | Month transaction rolled back; prior data intact | 6 |
| Unexpected exception | Logged with traceback; message to user | 1 |
| Invalid usage | argparse message | 2 |

Each month is one DuckDB transaction (delete the month's rows, insert, write audit). Parquet is staged then moved atomically.

## 13. Testing strategy [IMPLEMENTED]

Pytest, synthetic data only (no client data in fixtures), run in CI on every push to `main` and every pull request.

* **Loader:** discovery in any order, encodings, delimiters, BOM, missing columns, blank lines, embedded newlines, immutability, PII boundary.
* **Validation:** one test per rule and reason code, corrections documented, TEST/billing/duplicate handling, row accounting, Pandera contract.
* **Reason codes:** catalogue complete and in sync with documentation.
* **Database:** schema, constraints, dimension seeding, calendar, insertion, month replacement, rollback, any-order loading, daily counts.
* **Pipeline and CLI:** repeated runs, reprocessing, earlier months unchanged, dry run, exit codes, PII scans.

BRD A.4 also requires a test for **each measure**; those arrive with the measures (Week 2+).

## 14. Pipeline execution

```text
python -m civicpulse.cli run                      # process data/raw
python -m civicpulse.cli run --input data/raw     # explicit folder
python -m civicpulse.cli run --force              # reload unchanged months
python -m civicpulse.cli validate                 # dry run, writes nothing
python -m civicpulse.cli inspect                  # profile files, no personal data shown
python -m civicpulse.cli init-db                  # schema + dimensions only
python -m civicpulse.cli run --input tests/fixtures/demo   # synthetic demo
```

`run`: load config, discover files, read and validate structure, run checks, write valid and quarantined Parquet, create or update
DuckDB, rebuild the daily table, write the audit and quality note, print a summary. Acceptance 8 (clean machine, one command) is served by `docker compose run --rm civicpulse run`.

**Measurable targets [PROPOSED]** for BRD s10 expectations: load of all twelve files under 60 seconds on a laptop (observed: about 2 seconds for validation of all rows on a development machine);
`validate` produces no writes; rerun of unchanged files changes no rows.

## 15. Outstanding client decisions [OPEN]

Detailed in [client_questions.md](client_questions.md). Blocking measures: clock-ending event (E1) and how RESOLVED_DT is populated (E2); targets history (E3); the
24-hour clock for contaminated water (E4); reopening (E5); holidays (E6); incident grouping and resolution (E7, E8); the September export (E11); authoritative complaint ID (E12); Zone 7 split (E15);
tanker requests (E17); on-time definition and primary late-leak measure (E20, E21); privacy of LOCALITY (E24).

Temporary working choices, all reversible and listed in [decision_log.md](decision_log.md): tanker requests kept in scope; 7A/7B rolled up for reporting only; CLOSE_DT used as the **provisional** basis in the daily table;
`sla_metrics_enabled = false`.

**Risks:** September data may be wrong in time terms; RESOLVED_DT may be unusable; large share of rows depends on spelling-variant mapping; client turnaround for decisions after the BRD due dates (1 to 4 December).
