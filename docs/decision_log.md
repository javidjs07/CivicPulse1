# Decision log

Records decisions and temporary working choices so that each can be reviewed or reversed
(BRD Annexure A.4). **Status:** `CLIENT` (stated in the BRD or by the client), `PROPOSED`
(team choice awaiting review), `TEMPORARY` (a working choice because a client answer is missing).

| ID | Date | Decision | Status | Reason | Revisit when |
|---|---|---|---|---|---|
| D-001 | 2026-12-07 | Use pandas (not Polars) and pandera (not Great Expectations). | PROPOSED | Both allowed by BRD A.1; fewest moving parts. | Never, unless performance needs it. |
| D-002 | 2026-12-07 | Month of a file is taken from its name (`...YYYY_MM.csv`); month of a complaint is its REG_DT month. A mismatch is flagged `FILE_MONTH_MISMATCH`, not moved. | PROPOSED, rule 1 is CLIENT | BRD s11 rule 1. Moving rows between files would alter raw data. | E11 answered. |
| D-003 | 2026-12-07 | CONSUMER and MOBILE dropped at read time; no hashing. | CLIENT (A.3) | Acceptance 7. A hashed 10-digit phone number is easily reversed. | Never. |
| D-004 | 2026-12-07 | TEST, billing and duplicate-channel rows are **loaded and flagged** (`measure_scope`), not set aside. | PROPOSED | They are not data errors; keeping them keeps accounting and traceability while measures exclude them (BRD s11 rules 4, 6, 7). | Client prefers them in quarantine. |
| D-005 | 2026-12-07 | Duplicate identity = same COMP_NO + registration time + category + zone. Disagreeing groups are set aside `CONFLICTING_DUPLICATE_ID`. First row is canonical. | PROPOSED | BRD says same complaint via two channels is one; the rest is unspecified. | E12 answered. |
| D-006 | 2026-12-07 | TEST rows are classified before deduplication and never form duplicate groups. | PROPOSED | The files contain TEST rows that reuse real complaint numbers; merging would corrupt real complaints. | E13 answered. |
| D-007 | 2026-12-07 | Tanker requests stay **in scope** as their own category. | TEMPORARY | No agreed rule excludes them (OP5). | OP5 closed. |
| D-008 | 2026-12-07 | Category alias list (e.g. "Leakage - Main Line" to LEAKAGE, "Chamber overflow" to SEWER OVERFLOW, "No supply" to NO WATER) is in `config/settings.yaml`. | PROPOSED | Inferred from observed spellings. Affects the leak-repair answer. | E14 answered. |
| D-009 | 2026-12-07 | Zones 7A and 7B are kept as received, with `reporting_zone_key = ZONE 7` for trends. | PROPOSED | Zone 7 appears as 7A/7B from April 2026. | E15 answered. |
| D-010 | 2026-12-07 | Blank zone becomes `UNALLOCATED`; row loaded with `ZONE_BLANK_UNALLOCATED`. | CLIENT (s11 rule 5) | BRD. | OP4 answered. |
| D-011 | 2026-12-07 | September file is **not** time-shifted. It is flagged `FILE_TIMESTAMP_ANOMALY`. Modal hour 03:00 vs about 09:00 elsewhere. | PROPOSED | R5: nothing silently corrected; the cause is unknown (OP6). | E11 answered. |
| D-012 | 2026-12-07 | `RESOLVED_BEFORE_REGISTERED` is a **flag**, not a set-aside. RESOLVED_DT equals CLOSE_DT minus exactly 72 hours in all populated rows. | PROPOSED | Quarantining would remove most post-April rows and pre-judge OP1. | E1, E2 answered. |
| D-013 | 2026-12-07 | `CLOSE_BEFORE_REGISTERED` rows are set aside. | PROPOSED, check is CLIENT (R4) | Explicit in R4/R5. | E19 answered. |
| D-014 | 2026-12-07 | No SLA metric is computed (`sla_metrics_enabled: false`). The daily table counts "closed" by CLOSE_DT, labelled **provisional**. | TEMPORARY | OP1 to OP3 open. | OP1 closed. |
| D-015 | 2026-12-07 | Reprocessing replaces a month only when the file hash changes or `--force`; the audit log is append-only. | PROPOSED, R2 is CLIENT | Re-load must not duplicate or lose corrections. | Never. |
| D-016 | 2026-12-07 | Add `quarantined_rows` as a ninth table. | PROPOSED | Lets the regulator's request for excluded rows be answered by SQL (R5). | Review of design. |
| D-017 | 2026-12-07 | `fact_incidents` is created empty. | PROPOSED | Grouping and resolution rules are open (E7, E8). | OP2 closed. |
| D-018 | 2026-12-07 | Expected registration peak at 09:00 (tolerance 1 hour) is used to detect shifted files. | PROPOSED | BRD s3 describes a 9 am batch; seen in 11 of 12 files. | Layout changes. |
| D-019 | 2026-12-07 | Targets file is loaded into `dim_categories` only; when absent, targets are NULL. | PROPOSED | Never fabricate required inputs. | Targets history (OP3). |
| D-020 | 2026-12-07 | Repository publishes only synthetic data; the BRD and real exports stay out of Git. | CLIENT (A.3) and brief | Public repository. | Never. |
