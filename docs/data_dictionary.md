# Data dictionary

> **Status: PROPOSED.** Column handling and table design are the project team's proposals,
> validated against the structure of the files received, and subject to client confirmation.
> The warehouse section is generated from `sql/schema.sql` by
> `scripts/generate_data_dictionary.py`. Do not edit it by hand.

## 1. Source columns (monthly complaint-register exports)

All twelve files received share the same 11-column layout, UTF-8 encoding and comma delimiter.
The pipeline does not assume this: encoding, delimiter, column order and header case are detected
per file, and `RESOLVED_DT` is optional.

| Column | Meaning | Observed in the files received | Handling |
|---|---|---|---|
| `COMP_NO` | Complaint reference | `KJ` + 6 digits. Repeats when a complaint is logged through two channels. Some TEST rows reuse a real complaint's number. | Kept as `complaint_no`; duplicates linked, never deleted. Authoritative identifier is a client question. |
| `REG_DT` | When registered | Three formats: `dd-mm-yyyy hh:mm`, `dd/mm/yy hh:mm AM/PM`, `yyyy-mm-ddThh:mm:ss`. | Parsed strictly to `registered_at`. Unparseable -> `INVALID_DATE_FORMAT`. Defines the complaint's month. |
| `CLOSE_DT` | When closed | Blank while open; three formats; some earlier than `REG_DT`. | `closed_at`. Earlier than registration -> `CLOSE_BEFORE_REGISTERED` (set aside). |
| `COMP_TYPE` | Category | Many spellings per category; includes `TEST`, `BILLING`, `TANKER REQUEST`. | Mapped through a configured alias list (`CATEGORY_VARIANT_MAPPED`); raw text kept in `category_raw`. |
| `ZONE` | Area | Short and long forms; blank for about 4% of rows; Zone 7 becomes 7A/7B from April 2026. | Normalised (`ZONE_FORMAT_NORMALISED`); blank -> `UNALLOCATED`; unknown -> `UNKNOWN_ZONE`. |
| `STATUS` | Status | Upper and lower case mixed: OPEN, IN PROGRESS, RESOLVED, CLOSED. | Upper-cased (`CASE_NORMALISED`); other values -> `INVALID_STATUS`. |
| `SOURCE` | Channel | APP, PHONE, ZONE OFFICE, CM HELPLINE. | Kept as `source_channel`. |
| `CONSUMER` | Consumer name | **Personal data.** | **Dropped at the ingestion boundary; never stored, logged or reported.** |
| `MOBILE` | Phone number | **Personal data.** | **Dropped at the ingestion boundary; never stored, logged or reported.** |
| `LOCALITY` | Locality | Free text typed by agents; case and spacing variants. | Kept as `locality_raw`; `locality_key` (case-folded, punctuation and spaces removed) supports later incident grouping. |
| `RESOLVED_DT` | When marked resolved | Populated from April 2026 only. In the files received it is exactly 72 hours before `CLOSE_DT` on every populated row, so it often precedes registration. | Kept as `resolved_at`; `RESOLVED_BEFORE_REGISTERED` flagged, not set aside. Not used for any measure until open point 1 is answered. |

## 2. Targets file

`KJSL_complaints_targets.csv`: `COMP_TYPE`, `TIME_ALLOWED_HRS`, `CLOCK` (`WORKING` or `24X7`).
Loaded into `dim_categories` only; no SLA is calculated in Release 1.0 Week 1. If the file is
absent the target columns stay NULL, and nothing is invented.

## 3. Derived row fields

| Field | Values | Meaning |
|---|---|---|
| `disposition` | `LOADED`, `LOADED_CORRECTED` (`SET_ASIDE` lives in `quarantined_rows`) | Outcome of validation. |
| `measure_scope` | `IN_SCOPE`, `EXCLUDED_TEST`, `EXCLUDED_BILLING`, `EXCLUDED_DUPLICATE` | Whether measures count the row. Measures must filter on `IN_SCOPE`. |
| `corrections` | `;`-separated reason codes | Documented corrections applied to the row. |
| `row_id` | `<YYYY-MM>-<6-digit source row number>` | Stable trace key back to the raw file (`source_file`, `source_row_number`, `file_sha256`). |

## 4. Warehouse tables (DuckDB)

### `dim_categories`

Complaint categories with target hours and clock type (from the targets file). Lets measures join once instead of hard-coding categories.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `category_key` | VARCHAR | no | PK |
| `category_name` | VARCHAR | no |  |
| `time_allowed_hrs` | INTEGER | yes |  |
| `clock_type` | VARCHAR | yes |  |
| `is_billing` | BOOLEAN | no |  |
| `is_test` | BOOLEAN | no |  |
| `default_measure_scope` | VARCHAR | no |  |

### `dim_zones`

Service zones including `UNALLOCATED`; maps sub-zones 7A/7B to a reporting zone. PROPOSED roll-up pending client confirmation.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `zone_key` | VARCHAR | no | PK |
| `zone_name` | VARCHAR | no |  |
| `zone_number` | INTEGER | yes |  |
| `reporting_zone_key` | VARCHAR | no |  |
| `is_allocated` | BOOLEAN | no |  |

### `dim_calendar`

One row per date for daily analysis; working-day flag follows Mon-Sat. Public holidays are NULL until the client supplies the list.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `date_key` | DATE | no | PK |
| `year_num` | INTEGER | no |  |
| `month_num` | INTEGER | no |  |
| `month_start` | DATE | no |  |
| `day_of_month` | INTEGER | no |  |
| `iso_day_of_week` | INTEGER | no |  |
| `day_name` | VARCHAR | no |  |
| `is_working_day` | BOOLEAN | no |  |
| `is_public_holiday` | BOOLEAN | yes |  |
| `holiday_name` | VARCHAR | yes |  |

### `load_audit`

Append-only run log: file, rows read/loaded/set aside, duration, timestamps (BRD R3). Also records skipped and failed loads.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `run_id` | VARCHAR | no | PK |
| `source_file` | VARCHAR | no | PK |
| `source_month` | VARCHAR | no |  |
| `file_sha256` | VARCHAR | yes |  |
| `file_size_bytes` | BIGINT | yes |  |
| `encoding` | VARCHAR | yes |  |
| `delimiter` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `is_reprocess` | BOOLEAN | no |  |
| `rows_read` | INTEGER | no |  |
| `rows_loaded` | INTEGER | no |  |
| `rows_loaded_corrected` | INTEGER | no |  |
| `rows_set_aside` | INTEGER | no |  |
| `rows_excluded_measures` | INTEGER | no |  |
| `accounting_ok` | BOOLEAN | no |  |
| `warnings` | VARCHAR | yes |  |
| `message` | VARCHAR | yes |  |
| `started_at` | TIMESTAMP | no |  |
| `finished_at` | TIMESTAMP | no |  |
| `duration_seconds` | DOUBLE | no |  |
| `pipeline_version` | VARCHAR | no |  |

### `fact_incidents`

Grouped complaints (burst mains). Schema only in Week 1; populated once the client settles the grouping and resolution rules (BRD R15-R17, open point 2).

| Column | Type | Nullable | Key |
|---|---|---|---|
| `incident_id` | VARCHAR | no | PK |
| `category_key` | VARCHAR | no |  |
| `zone_key` | VARCHAR | no |  |
| `locality_key` | VARCHAR | no |  |
| `first_registered_at` | TIMESTAMP | no |  |
| `last_registered_at` | TIMESTAMP | no |  |
| `complaint_count` | INTEGER | no |  |
| `window_hours` | INTEGER | no |  |
| `is_resolved` | BOOLEAN | yes |  |
| `built_at` | TIMESTAMP | no |  |

Foreign keys: `category_key` -> `dim_categories`; `zone_key` -> `dim_zones`.

### `fact_complaints`

One row per loaded source row, including TEST, billing and duplicate entries (flagged by `measure_scope`) so every loaded row stays traceable. Personal data is not stored.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `row_id` | VARCHAR | no | PK |
| `complaint_no` | VARCHAR | no |  |
| `source_month` | VARCHAR | no |  |
| `source_file` | VARCHAR | no |  |
| `source_row_number` | INTEGER | no |  |
| `file_sha256` | VARCHAR | no |  |
| `registered_at` | TIMESTAMP | no |  |
| `closed_at` | TIMESTAMP | yes |  |
| `resolved_at` | TIMESTAMP | yes |  |
| `registered_date` | DATE | no |  |
| `registration_month` | DATE | no |  |
| `category_raw` | VARCHAR | no |  |
| `category_key` | VARCHAR | no |  |
| `zone_raw` | VARCHAR | yes |  |
| `zone_key` | VARCHAR | no |  |
| `status_raw` | VARCHAR | no |  |
| `status` | VARCHAR | no |  |
| `source_channel` | VARCHAR | no |  |
| `locality_raw` | VARCHAR | yes |  |
| `locality_key` | VARCHAR | yes |  |
| `disposition` | VARCHAR | no |  |
| `corrections` | VARCHAR | yes |  |
| `measure_scope` | VARCHAR | no |  |
| `is_duplicate` | BOOLEAN | no |  |
| `duplicate_of_row_id` | VARCHAR | yes |  |
| `duplicate_entry_count` | INTEGER | no |  |
| `resolved_before_registered` | BOOLEAN | no |  |
| `file_month_mismatch` | BOOLEAN | no |  |
| `incident_id` | VARCHAR | yes |  |
| `load_run_id` | VARCHAR | no |  |

Foreign keys: `registered_date` -> `dim_calendar`; `category_key` -> `dim_categories`; `zone_key` -> `dim_zones`; `incident_id` -> `fact_incidents`.

### `fact_daily_complaints`

Daily opened / closed / open-at-end-of-day counts by category and zone (BRD R9). Counts only; closing basis is PROVISIONAL (CLOSE_DT).

| Column | Type | Nullable | Key |
|---|---|---|---|
| `date_key` | DATE | no | PK |
| `category_key` | VARCHAR | no | PK |
| `zone_key` | VARCHAR | no | PK |
| `opened_count` | INTEGER | no |  |
| `closed_count` | INTEGER | no |  |
| `open_end_of_day_count` | INTEGER | no |  |
| `built_at` | TIMESTAMP | no |  |

Foreign keys: `date_key` -> `dim_calendar`; `category_key` -> `dim_categories`; `zone_key` -> `dim_zones`.

### `quarantined_rows`

Rows set aside with reason codes and non-personal raw values, so the regulator's possible request for excluded rows can be answered (BRD R5). Added beyond the 8 proposed tables.

| Column | Type | Nullable | Key |
|---|---|---|---|
| `row_id` | VARCHAR | no | PK |
| `source_month` | VARCHAR | no |  |
| `source_file` | VARCHAR | no |  |
| `source_row_number` | INTEGER | no |  |
| `file_sha256` | VARCHAR | no |  |
| `reason_codes` | VARCHAR | no |  |
| `reason_details` | VARCHAR | yes |  |
| `complaint_no` | VARCHAR | yes |  |
| `reg_dt_raw` | VARCHAR | yes |  |
| `close_dt_raw` | VARCHAR | yes |  |
| `resolved_dt_raw` | VARCHAR | yes |  |
| `category_raw` | VARCHAR | yes |  |
| `zone_raw` | VARCHAR | yes |  |
| `status_raw` | VARCHAR | yes |  |
| `source_raw` | VARCHAR | yes |  |
| `locality_raw` | VARCHAR | yes |  |
| `load_run_id` | VARCHAR | no |  |

### `data_quality_issues`

Every row- and file-level finding with its reason code, severity and effect; feeds the monthly data-quality note (BRD R7).

| Column | Type | Nullable | Key |
|---|---|---|---|
| `issue_id` | VARCHAR | no | PK |
| `row_id` | VARCHAR | yes |  |
| `source_month` | VARCHAR | no |  |
| `source_file` | VARCHAR | no |  |
| `source_row_number` | INTEGER | yes |  |
| `scope` | VARCHAR | no |  |
| `reason_code` | VARCHAR | no |  |
| `severity` | VARCHAR | no |  |
| `effect` | VARCHAR | no |  |
| `field` | VARCHAR | yes |  |
| `detail` | VARCHAR | yes |  |
| `disposition` | VARCHAR | no |  |
| `load_run_id` | VARCHAR | no |  |

## 5. Index and query-optimisation notes

* Primary keys carry DuckDB's automatic indexes. No secondary indexes are created: at the
  expected size (about 32,000 rows per year) full scans over column storage are fast, and extra
  indexes would slow bulk loads.
* Rows are inserted in registration order, so DuckDB's min/max zone maps prune date-range scans.
* `fact_daily_complaints` is pre-aggregated so dashboard filters answer from a small table.
* Parquet files (`data/processed/complaints/`, `quarantine/`, `issues/`) are the portable copy of
  the data; DuckDB tables are loaded from the same frames in one transaction per month.
