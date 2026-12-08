# CivicPulse: first list of questions for the client

| | |
|---|---|
| **To** | Rekha Chouhan, Head of Customer Services, Kshipra Jal Seva Limited |
| **From** | CivicPulse project team, LogicVeda Technologies |
| **Re** | Business Requirements Document LV/DEL/BRD/2026-121 v1.0, first-round clarifications |
| **Channel** | Team Workspace (per BRD s1 and s13) |
| **Status** | DRAFT, to be sent after mentor review. No answers have been assumed. |

Thank you for the BRD. We have read it and loaded the twelve monthly exports into a test
environment to check our understanding. Below are the questions we cannot answer ourselves.
Where a question concerns something we saw in the files, we say what we saw, so that you or
Mr. Verma can check it quickly. We have **not** guessed answers; where we continue working in
the meantime, we say so and mark the working assumption as temporary.

**How to read this list.** *Essential* questions block a figure that management or the regulator
will see; we ask for these first. *Optional* questions improve the product but do not block it.
Question numbers refer to BRD open points (OP) and requirements (R) where relevant.

---

## Part 1. Essential questions

These are ordered by how much they block. Items 1 to 4 decide the headline answer to the
board's leak-repair question.

### A. SLA definitions

| # | Question | Why we need it | What we saw / what is blocked |
|---|---|---|---|
| **E1** | Does the time-allowed clock stop at **RESOLVED_DT** (when the fitter's work is marked done) or at **CLOSE_DT** (when the system closes the complaint)? (OP1; R12, R13) | Every resolution-time and on-time figure depends on it. | BRD s3 says the system turns RESOLVED into CLOSED three days later unless the consumer objects, so CLOSE_DT may include a 3-day waiting period that is not repair time. **Blocked:** all time-to-resolve and within-time measures. |
| **E2** | How is **RESOLVED_DT** populated? In every file where it appears (from April 2026), it equals CLOSE_DT minus exactly 72 hours on every populated row. For most rows this puts it **before** the complaint was registered. | We need to know whether RESOLVED_DT is a real timestamp, a calculated field, or a data-export issue, before we can rely on it for any figure. | Pattern is exact, not approximate. We have not changed any value; the rows are flagged `RESOLVED_BEFORE_REGISTERED`. If the answer to E1 is CLOSE_DT, this matters less, but we should still understand it. |
| **E3** | What are the **exact time allowed per complaint category**, and did any of them change during Nov 2025 to Oct 2026? (OP3; R18) | Targets drive "within time" and the leak-repair answer. | The targets file lists six categories with hours and a clock type. We have not seen any history. **Blocked:** on-time share for any month before the latest targets took effect. |
| **E4** | The targets file marks **CONTAMINATED WATER** as a 24-hour clock, but BRD R19 names only sewer overflow and no-water for the 24-hour clock. Which is correct? | Different clocks give different on-time results. | Discrepancy between two client documents. |
| **E5** | How should **reopened complaints** be treated? BRD s11 says they keep the original registration time. How does the register show that a complaint was reopened (a status, a new row, a changed date)? | We cannot detect reopenings from the columns we receive, and cannot apply the rule without knowing how they appear. | No column identifies a reopening. **Blocked:** correct clock for reopened complaints. |
| **E6** | **Public holidays:** please send the list of dates that should be excluded from working time (R21). BRD s14 expected it by 28 November. Also, are weekends and holidays excluded for all working-hours categories, with 24-hour categories counting every hour? | Needed to compute working hours. | We assume nothing; the calendar currently leaves holidays unknown. |

### B. Incident handling

| # | Question | Why we need it | What we saw / what is blocked |
|---|---|---|---|
| **E7** | How should an incident be identified? BRD R15 groups complaints of the same type, zone and locality "within 6 hours". Does this mean (a) each complaint is within 6 hours of the **previous** one in the group (chain), or (b) all are within 6 hours of the **first** one? | The two readings give different incident counts for long events. | **Blocked:** incident table (R15, R16). |
| **E8** | When is an **incident resolved**? BRD R17 says when its last complaint is resolved; Ms. Joshi is unsure (OP2). Should it be the last complaint, or when the main repair is done? | Defines incident-level resolution time. | **Blocked:** incident-level on-time measures. |
| **E9** | **Locality** is free text typed by agents (for example the same place spelled with different capitalisation or spacing). May we treat spellings that differ only in case, spaces or punctuation as the same locality? Should we send you the full list of distinct localities to confirm? | Incident grouping depends on locality matching. | We derive a matching key by removing case, spaces and punctuation; this is a proposal only. |
| **E10** | Should a **burst-main incident** carry its own category or flag in reporting (the weekly status form says "burst mains to be noted in remarks")? How should incident-level reporting differ from complaint-level reporting on the weekly and regulator forms? | R16 says the board sees incidents and the regulator sees complaints. | Needed to design the two views consistently. |

### C. Data quality

| # | Question | Why we need it | What we saw / what is blocked |
|---|---|---|---|
| **E11** | **What is different about the September 2026 export?** (OP6, due before loading.) In that file, registration times peak around **03:00** instead of the **09:00** seen in every other month (consistent with the morning batch keying described in BRD s3), and four rows registered late on 31 August appear in the September file. This looks like a time shift of roughly six hours. | If real, every September time-based figure is wrong (resolution times, working-hours clock, month of registration for late-night complaints). | We have **not** altered any September value. The pipeline flags the file (`FILE_TIMESTAMP_ANOMALY`). Please confirm cause (for example a different export time zone) and the correct fix, or send a re-export. **Blocked:** September time-based measures. |
| **E12** | What is the **authoritative complaint identifier**, and how should duplicates across channels be recognised? We treat rows with the same COMP_NO, registration time, category and zone as one complaint logged twice. | Defines "one complaint" (BRD s11 rule 7). | Duplicates are common and almost always agree on those fields. We keep every row, link duplicates to the first one, and count each complaint once. We set aside any group whose rows **disagree**, for you to review. |
| **E13** | Some **TEST** rows reuse the complaint number of a real complaint. Is that expected, and should a TEST row ever be linked to the real complaint? | We do not want to merge a test row into a genuine complaint. | We classify TEST rows first and never treat them as duplicates of real complaints. |
| **E14** | **Which reference lists are authoritative** for categories and zones? We have inferred them from the data. Please confirm or correct: (a) the category spellings we map to each category (for example "Leak", "Leakage - Main Line", and "LEAKAGE." all to Leakage; "Chamber overflow" and "Sewerage overflow" to Sewer Overflow; "No supply" to No Water); (b) the zone list. | A wrong mapping moves complaints between categories and changes headline results. | List of proposed mappings is in `config/settings.yaml`. In particular, is "Leakage - Main Line" the same category as plain leakage for the **leak-repair target**? |
| **E15** | **Zone 7:** files from Nov 2025 to Mar 2026 use "Zone 7"; from April 2026 the files use "Zone 7A" and "Zone 7B". Was Zone 7 split in April? For the twelve-month trend, may we **combine 7A and 7B back into Zone 7**? Is the "12 zones" in the BRD counting Zone 7 as one? | The board question asks for a trend by zone across all twelve months. | Without a roll-up, Zone 7 would appear to vanish in April. We keep 7A and 7B distinct in the data and add a reporting-zone column. |
| **E16** | How should **non-consumer complaints with no zone** be placed in a zone? (OP4.) About 4% of rows have a blank zone. | We report them as "Unallocated" (BRD s11 rule 5). We need to know whether staff can supply a rule, such as locality to zone. | **Unallocated** zones are visible in all results. |
| **E17** | Are **tanker requests** complaints? (OP5.) | They are 3 to 4% of rows and would change totals. | We currently **keep them in scope as their own category**, because no agreed rule excludes them. This is a temporary working choice. |
| **E18** | How should **missing dates** be handled? We set aside rows whose registration date is blank or unreadable, and rows marked CLOSED with no closing date. Rows still open with a blank closing date are normal. | Confirms the rule matches your meaning of "closed". | Rows set aside are listed with a reason code, not deleted. |
| **E19** | Some rows have a **closing time earlier than the registration time**. We set these aside (about 1% of rows). Should we do that, or is there a known cause (such as time zone or manual entry error) with a better correction? | Avoids losing real complaints. | Rows are held with reason code `CLOSE_BEFORE_REGISTERED` and are available on request. |

### D. Reporting

| # | Question | Why we need it | What we saw / what is blocked |
|---|---|---|---|
| **E20** | **What is the definition of "on-time resolution"** (R13)? Is it resolved within the allowed hours, with equal-to-limit counting as on time? | Determines the regulator's "within time" and "late" columns. | **Blocked:** regulator return. |
| **E21** | **What should management treat as the primary measure of "late leak repairs"?** Options include: share of leak complaints beyond the allowed time; count of late repairs; or share of leak **incidents** beyond the allowed time. | The board question is "which zones miss the leak repair target most often". | We need one primary measure so the answer is unambiguous. We will show others as supporting evidence. |
| **E22** | **Which figures must appear in the regulator return**, and in what format? The sample layout shows Registered, Within time, Late, Pending, % within time by type. Are there other rows or columns, and is the return filed once per month by the 10th with no restatement (R23)? | Defines the return design. | The return is whole-number formatted (BRD s11 rule 8). Please confirm "pending" means open at month end. |
| **E23** | The sample report formats show an empty "Week ending" and "Month" field. Is it right that **billing disputes** are fully excluded from both reports? | Confirms BRD s5.2 applies to the regulator return. | About 9% of rows are billing; we exclude them from all measures. |

### E. Privacy

| # | Question | Why we need it | What we saw / what is blocked |
|---|---|---|---|
| **E24** | **Which personal fields must be removed or masked?** We remove CONSUMER and MOBILE at the moment a file is read; they are never stored, logged or shown. Is **LOCALITY** (free text) acceptable to show in management reports? Could it contain a house address or name? | BRD Annexure A.3 forbids personal data outside raw files. | Locality is stored. Please confirm whether it may appear in zone-engineer overdue lists and management reports. |

---

## Part 2. Optional clarifications

| # | Question | Context |
|---|---|---|
| **O1** | Which row should be the "primary" record of a duplicate pair (for example prefer the zone-office entry)? | We use the first row in the file. It does not change any count. |
| **O2** | Should a complaint registered after 5:30 pm or on a Sunday start its working-hours clock at the next working time? | Common convention; needs confirmation before SLA calculation. |
| **O3** | Are IN PROGRESS and OPEN treated the same for backlog? | Both currently count as open. |
| **O4** | Will the export layout (column names, order, date formats) stay the same for future months? | The pipeline detects layout changes and rejects a file with missing required columns. |
| **O5** | Should data-quality notes (counts by reason code) go to Mr. Verma monthly? | Prepared automatically; delivery method is open. |
| **O6** | Is the "Remarks" column on the weekly status form needed in the dashboard? | Free-text remarks are not in the exports. |
| **O7** | What zone-engineer view is preferred on a phone (overdue list first, per BRD s6)? | Needed from Week 3. |
| **O8** | Is a copy of the previously filed April return available for our regression check (acceptance 6)? | To confirm our figures match. |

---

## Part 3. What we will do while waiting

* Continue building loading, checking and storage, which do not depend on these answers.
* **Not calculate any SLA metric** (time to resolve, within-time share, overdue list) until E1, E3, E5 and E6 are answered. The daily table shows counts only, with a clearly labelled provisional closing basis.
* Record every temporary working choice in `docs/decision_log.md` with its reason, so it can be reversed.
* Raise any question not answered by its BRD due date in our Friday status note.

*Prepared by the CivicPulse project team. Names of individual team members are intentionally not
listed here.*
