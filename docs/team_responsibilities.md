# Team workstreams

> **Status: PROPOSED.** This describes five *workstreams*, not people. **No individual is assigned
> here.** Names are to be added only after each teammate has agreed, and recorded by the team lead
> (BRD Annexure A.4 requires each person to commit their own work from their own account).
> Per BRD s12, every team member will present what they built at the review and be asked to make a
> small change on the spot, so each workstream owner must understand their code well.

| # | Workstream | Owner |
|---|---|---|
| 1 | Loader | *to be agreed* |
| 2 | Checks | *to be agreed* |
| 3 | Warehouse | *to be agreed* |
| 4 | Measures | *to be agreed* |
| 5 | Dashboard and Report | *to be agreed* |

```mermaid
flowchart LR
    L[1 Loader] --> C[2 Checks] --> W[3 Warehouse] --> M[4 Measures] --> D[5 Dashboard and Report]
    Cl[Client decisions] -.-> C
    Cl -.-> M
    Cl -.-> D
```

## 1. Loader: source ingestion and file management

* **Inputs:** monthly CSV files and the targets file in `data/raw/`; `config/settings.yaml`.
* **Outputs:** a `RawFile` per month (rows, hash, encoding, delimiter, counts) with personal data already removed; discovery errors.
* **Responsibilities:** file discovery in any order; encoding and delimiter detection; SHA-256 fingerprinting; row counting including malformed rows; never modifying raw files; dropping CONSUMER and MOBILE at the boundary; investigating the September 2026 file with the client before analysis.
* **Code:** `ingestion/loader.py`; tests in `test_loader.py`.
* **Depends on:** nothing upstream. **Feeds:** Checks. **Client dependency:** E11 (September).
* **Acceptance link:** 1, 2, 8; R1, R3.

## 2. Checks: validation, cleaning and quarantine

* **Inputs:** `RawFile`; category, zone, status lists and date formats from configuration.
* **Outputs:** loaded rows (with disposition, corrections, measure scope, duplicate links), quarantined rows with reason codes, an issues log, file-level warnings.
* **Responsibilities:** one rule per reason code with a test; maintaining the reason-code catalogue; deduplication; enforcing rows read = loaded + set aside; the Pandera contract; the monthly data-quality note.
* **Code:** `validation/checks.py`, `validation/reason_codes.py`, `pipeline/quality_note.py`; tests in `test_validation.py`, `test_reason_codes.py`.
* **Depends on:** Loader. **Feeds:** Warehouse. **Client dependency:** E12 to E19.
* **Acceptance link:** 1, 7; R4 to R7.

## 3. Warehouse: DuckDB schema, Parquet and data modelling

* **Inputs:** loaded, quarantined and issue frames from Checks; dimension definitions; targets.
* **Outputs:** Parquet files; DuckDB tables; `load_audit`; transactional, repeatable monthly loads.
* **Responsibilities:** `sql/schema.sql`; keys and constraints; dimension seeding; the calendar and holiday data when supplied; month replacement (re-load changes nothing, corrections are respected); `fact_incidents` once rules are agreed; the data dictionary.
* **Code:** `warehouse/database.py`, `sql/schema.sql`, `pipeline/runner.py` (Parquet staging); tests in `test_database.py`, `test_pipeline.py`.
* **Depends on:** Checks. **Feeds:** Measures. **Client dependency:** E15, E6.
* **Acceptance link:** 2, 6, 7; R2, R8, R9.

## 4. Measures: SQL metrics, SLA calculations and business rules

* **Inputs:** `fact_complaints`, dimensions, calendar, targets; business rules from configuration.
* **Outputs:** one documented SQL definition per measure: registered / resolved / open by day, type, zone; time to resolve (median and 90th percentile); share within time allowed; backlog and age; overdue list; incident measures; regulator return (whole numbers) and weekly status; the primary late-leak measure for the board question.
* **Responsibilities:** each measure defined once and computed in one place (R10); working-hours and 24-hour clocks; percentages to one decimal place; filtering on `measure_scope = 'IN_SCOPE'`; a test per measure; **no SLA measure until the clock-ending event, holidays, reopening and targets are confirmed**.
* **Code (future):** `sql/` and a measures module. Not started in Week 1 beyond `daily_metrics.sql`.
* **Depends on:** Warehouse and the client's answers. **Feeds:** Dashboard and Report. **Client dependency:** E1 to E8, E20 to E22.
* **Acceptance link:** 3 to 6; R11 to R24.

## 5. Dashboard and Report: Streamlit visualisations and management findings

* **Inputs:** measure outputs only (no direct row-level personal data).
* **Outputs:** a Streamlit dashboard (filters for date, category, zone; ranked zones; daily and backlog trends; overdue list first on a phone for zone engineers); a findings report (at most six charts and three recommendations) with a direct answer to the board question, its evidence and limits.
* **Responsibilities:** readability from the back of a room; figures within two seconds of changing a filter; every figure reproducible by a shown query (R28); no names or phone numbers anywhere; honest statement of confidence.
* **Code (future):** `src/civicpulse/dashboard/` (Streamlit is an optional dependency).
* **Depends on:** Measures. **Client dependency:** E21, E24, O7.
* **Acceptance link:** 9, 10; R25 to R30.

## Hand-offs and working practice

* Interfaces are the data frames and tables above; change them only through a reviewed pull request and update the data dictionary.
* All changes go through pull requests with passing CI; decisions go in `decision_log.md`.
