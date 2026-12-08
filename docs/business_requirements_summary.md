# Business requirements summary

A working summary, in the team's own words, of BRD LV/DEL/BRD/2026-121 v1.0 (24 Nov 2026). The BRD is
confidential to the project team and is **not** stored in this repository; this summary is a reading aid
and does not replace it. Where the two differ, the BRD and later client answers win.

## Context
KJSL supplies water and runs sewers in Ujjain (about 1.1 lakh connections, 12 zones). Complaints from
phone, zone offices, app and the CM helpline reach one register. Management gets a hand-built weekly
report; the regulator has queried two monthly returns because figures differ from internal reports.

**Board question:** which zones miss the leak repair target most often, and is it getting better or worse over Nov 2025 to Oct 2026?

## Scope
In: twelve monthly exports, checking and organising data, agreed measures, incidents, time allowed, the regulator's monthly figures, a dashboard, a findings report.
Out: billing disputes (identify and exclude), forecasting (Release 2.0), changes to the register, network data.

## Requirement groups (priority: M must, S should)
| Group | Refs | Gist |
|---|---|---|
| Getting data in | R1 to R3 (M) | One command per month in any order; reload creates no duplicates and loses no corrections; run log with rows read/loaded/set aside/time. |
| Checking data | R4 to R6 (M), R7 (S) | Check structure, values, sense; set aside with a reason code (not dropped, not silently corrected); read = loaded + set aside; monthly quality note. |
| Organising data | R8 to R10 (M) | Complaint, category, zone, calendar tables from documented SQL; a daily table; each measure defined once. |
| Measures | R11 to R14 (M) | Registered/resolved/open; median and 90th percentile resolution hours; share within time; backlog and age. |
| Incidents | R15, R16 (M), R17 (S) | Same type, zone, locality within 6 hours form an incident; every measure by complaints and incidents; incident resolved when last complaint resolved (disputed). |
| Time allowed | R18, R19, R20 (M), R21 (S) | Targets file; 24-hour clock for sewer overflow and no-water, working hours otherwise; overdue list; holidays excluded. |
| Regulator return | R22, R23 (M), R24 (S) | Layout from the formats file; a filed month never changes when later months load; zone-wise internal version. |
| Dashboard | R25, R26, R28 (M), R27 (S) | Web dashboard with filters, ranked zones, trends; every figure reproducible by a query; two-second response. |
| Findings | R29, R30 (M) | At most six charts and three recommendations; direct answer to the board question with evidence and limits. |

## Agreed business rules (BRD s11)
1. A complaint belongs to its registration month. 2. The clock starts at registration; when it stops is open. 3. Working hours 10:00 to 17:30, Monday to Saturday. 4. Billing is excluded from every measure. 5. No zone means "Unallocated". 6. TEST rows are not complaints. 7. One complaint via two channels counts once. 8. Percentages to one decimal place; the return uses whole numbers. 9. A reopened complaint keeps its original registration time. 10. Nothing in the raw files is changed.

## Open points (BRD s15)
1 clock stops at RESOLVED or CLOSED (due 1 Dec); 2 when an incident is resolved (2 Dec); 3 whether time allowed changed (2 Dec); 4 zone for non-consumers (4 Dec); 5 tanker requests (4 Dec); 6 why September differs (before loading).

## Acceptance (BRD s12)
Twelve files load with read = loaded + set aside (31,845 rows); reloading changes nothing; three figures reproduced by a live query; burst-main day matches a hand count; a regulator month matches a hand calculation; April return identical before and after October; no name or phone outside raw files; one-command rebuild on a clean machine; board question answered with checkable numbers; the client's five-question walkthrough passes. Each team member presents and changes their own part live.

## Conditions set by LogicVeda (Annexure A)
Python 3.11+, DuckDB over Parquet, pandas or Polars, pandera or Great Expectations, Streamlit, Docker, GitHub Actions; no forecasting tools yet. One repository, reviewed pull requests, tests per rule and per measure, a decision log, personal data kept out of dashboard, report, logs, screenshots and repository.
