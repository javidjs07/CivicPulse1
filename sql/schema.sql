-- CivicPulse DuckDB schema (PROPOSED design, Release 1.0 Week 1).
-- Idempotent: safe to run repeatedly. Personal data (CONSUMER, MOBILE) is NOT stored.
-- Full column documentation: docs/data_dictionary.md and docs/technical_design.md s7.

-- ---------------------------------------------------------------- dimensions
CREATE TABLE IF NOT EXISTS dim_categories (
    category_key          VARCHAR PRIMARY KEY,      -- canonical name, e.g. 'LEAKAGE'
    category_name         VARCHAR NOT NULL,
    time_allowed_hrs      INTEGER,                  -- from targets file; NULL if file absent
    clock_type            VARCHAR,                  -- 'WORKING' | '24X7' | NULL (not yet supplied)
    is_billing            BOOLEAN NOT NULL,
    is_test               BOOLEAN NOT NULL,
    default_measure_scope VARCHAR NOT NULL          -- IN_SCOPE | EXCLUDED_BILLING | EXCLUDED_TEST
);

CREATE TABLE IF NOT EXISTS dim_zones (
    zone_key           VARCHAR PRIMARY KEY,         -- 'ZONE 4', 'ZONE 7A', 'UNALLOCATED'
    zone_name          VARCHAR NOT NULL,
    zone_number        INTEGER,                     -- NULL for UNALLOCATED
    reporting_zone_key VARCHAR NOT NULL,            -- 7A/7B roll up to 'ZONE 7' (PROPOSED)
    is_allocated       BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_calendar (
    date_key          DATE PRIMARY KEY,
    year_num          INTEGER NOT NULL,
    month_num         INTEGER NOT NULL,
    month_start       DATE NOT NULL,
    day_of_month      INTEGER NOT NULL,
    iso_day_of_week   INTEGER NOT NULL,             -- 1 = Monday ... 7 = Sunday
    day_name          VARCHAR NOT NULL,
    is_working_day    BOOLEAN NOT NULL,             -- Mon-Sat (BRD s11 rule 3); holidays not yet applied
    is_public_holiday BOOLEAN,                      -- NULL = holiday list not yet supplied (BRD R21)
    holiday_name      VARCHAR
);

-- ---------------------------------------------------------------- audit
CREATE TABLE IF NOT EXISTS load_audit (
    run_id                  VARCHAR NOT NULL,
    source_file             VARCHAR NOT NULL,
    source_month            VARCHAR NOT NULL,        -- 'YYYY-MM'
    file_sha256             VARCHAR,
    file_size_bytes         BIGINT,
    encoding                VARCHAR,
    delimiter               VARCHAR,
    status                  VARCHAR NOT NULL,        -- SUCCESS | SKIPPED_ALREADY_LOADED | REJECTED | FAILED
    is_reprocess            BOOLEAN NOT NULL,
    rows_read               INTEGER NOT NULL,
    rows_loaded             INTEGER NOT NULL,
    rows_loaded_corrected   INTEGER NOT NULL,        -- subset of rows_loaded
    rows_set_aside          INTEGER NOT NULL,
    rows_excluded_measures  INTEGER NOT NULL,        -- subset of rows_loaded (TEST/BILLING/duplicate)
    accounting_ok           BOOLEAN NOT NULL,        -- rows_read = rows_loaded + rows_set_aside
    warnings                VARCHAR,
    message                 VARCHAR,
    started_at              TIMESTAMP NOT NULL,      -- UTC
    finished_at             TIMESTAMP NOT NULL,      -- UTC
    duration_seconds        DOUBLE NOT NULL,
    pipeline_version        VARCHAR NOT NULL,
    PRIMARY KEY (run_id, source_file)
);

-- ---------------------------------------------------------------- facts
-- One row per incident (grouped complaints). Populated in a later week once the client
-- settles the grouping algorithm and resolution rule (BRD R15-R17, open point 2).
CREATE TABLE IF NOT EXISTS fact_incidents (
    incident_id         VARCHAR PRIMARY KEY,
    category_key        VARCHAR NOT NULL REFERENCES dim_categories (category_key),
    zone_key            VARCHAR NOT NULL REFERENCES dim_zones (zone_key),
    locality_key        VARCHAR NOT NULL,
    first_registered_at TIMESTAMP NOT NULL,
    last_registered_at  TIMESTAMP NOT NULL,
    complaint_count     INTEGER NOT NULL,
    window_hours        INTEGER NOT NULL,
    is_resolved         BOOLEAN,                     -- NULL until open point 2 is closed
    built_at            TIMESTAMP NOT NULL
);

-- One row per loaded source row (TEST, billing and duplicate entries included, flagged
-- by measure_scope, so every loaded row stays traceable). Measures MUST filter on
-- measure_scope = 'IN_SCOPE'.
CREATE TABLE IF NOT EXISTS fact_complaints (
    row_id                    VARCHAR PRIMARY KEY,   -- '<YYYY-MM>-<6-digit source row>'
    complaint_no              VARCHAR NOT NULL,      -- COMP_NO (not unique: channel duplicates)
    source_month              VARCHAR NOT NULL,      -- month of the source file
    source_file               VARCHAR NOT NULL,
    source_row_number         INTEGER NOT NULL,
    file_sha256               VARCHAR NOT NULL,
    registered_at             TIMESTAMP NOT NULL,
    closed_at                 TIMESTAMP,
    resolved_at               TIMESTAMP,             -- populated from April 2026 only
    registered_date           DATE NOT NULL REFERENCES dim_calendar (date_key),
    registration_month        DATE NOT NULL,         -- BRD rule 1: month of registration
    category_raw              VARCHAR NOT NULL,
    category_key              VARCHAR NOT NULL REFERENCES dim_categories (category_key),
    zone_raw                  VARCHAR,
    zone_key                  VARCHAR NOT NULL REFERENCES dim_zones (zone_key),
    status_raw                VARCHAR NOT NULL,
    status                    VARCHAR NOT NULL,
    source_channel            VARCHAR NOT NULL,
    locality_raw              VARCHAR,
    locality_key              VARCHAR,
    disposition               VARCHAR NOT NULL,      -- LOADED | LOADED_CORRECTED
    corrections               VARCHAR,               -- ';'-separated reason codes
    measure_scope             VARCHAR NOT NULL,      -- IN_SCOPE | EXCLUDED_*
    is_duplicate              BOOLEAN NOT NULL,
    duplicate_of_row_id       VARCHAR,
    duplicate_entry_count     INTEGER NOT NULL,
    resolved_before_registered BOOLEAN NOT NULL,
    file_month_mismatch       BOOLEAN NOT NULL,
    incident_id               VARCHAR REFERENCES fact_incidents (incident_id),
    load_run_id               VARCHAR NOT NULL       -- run that loaded this row
);

-- Daily snapshot by category and zone. Rebuilt by sql/daily_metrics.sql.
CREATE TABLE IF NOT EXISTS fact_daily_complaints (
    date_key               DATE NOT NULL REFERENCES dim_calendar (date_key),
    category_key           VARCHAR NOT NULL REFERENCES dim_categories (category_key),
    zone_key               VARCHAR NOT NULL REFERENCES dim_zones (zone_key),
    opened_count           INTEGER NOT NULL,
    closed_count           INTEGER NOT NULL,         -- PROVISIONAL basis: CLOSE_DT (open point 1)
    open_end_of_day_count  INTEGER NOT NULL,
    built_at               TIMESTAMP NOT NULL,
    PRIMARY KEY (date_key, category_key, zone_key)
);

-- Rows set aside, with reason codes (no personal data). Supports regulator queries (BRD R5).
CREATE TABLE IF NOT EXISTS quarantined_rows (
    row_id            VARCHAR PRIMARY KEY,
    source_month      VARCHAR NOT NULL,
    source_file       VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL,
    file_sha256       VARCHAR NOT NULL,
    reason_codes      VARCHAR NOT NULL,
    reason_details    VARCHAR,
    complaint_no      VARCHAR,
    reg_dt_raw        VARCHAR,
    close_dt_raw      VARCHAR,
    resolved_dt_raw   VARCHAR,
    category_raw      VARCHAR,
    zone_raw          VARCHAR,
    status_raw        VARCHAR,
    source_raw        VARCHAR,
    locality_raw      VARCHAR,
    load_run_id       VARCHAR NOT NULL
);

-- Every finding (row- or file-level) with its reason code, for the monthly quality note.
CREATE TABLE IF NOT EXISTS data_quality_issues (
    issue_id          VARCHAR PRIMARY KEY,          -- '<row_id>|<code>|<field>' or '<month>|FILE|<code>'
    row_id            VARCHAR,                      -- NULL for file-level issues
    source_month      VARCHAR NOT NULL,
    source_file       VARCHAR NOT NULL,
    source_row_number INTEGER,
    scope             VARCHAR NOT NULL,             -- ROW | FILE
    reason_code       VARCHAR NOT NULL,
    severity          VARCHAR NOT NULL,             -- ERROR | WARNING | INFO
    effect            VARCHAR NOT NULL,             -- SET_ASIDE | CORRECTED | FLAGGED | EXCLUDED | FILE
    field             VARCHAR,
    detail            VARCHAR,
    disposition       VARCHAR NOT NULL,
    load_run_id       VARCHAR NOT NULL
);
