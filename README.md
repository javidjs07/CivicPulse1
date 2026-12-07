# CivicPulse

**Service analytics platform for Kshipra Jal Seva Limited (KJSL), Ujjain.** Release 1.0, Data Science and Analytics internship (LogicVeda Technologies).

> ## ⚠️ CONFIDENTIALITY WARNING
> **This repository is PUBLIC.** Client complaint files contain **names and phone numbers** and are confidential.
> **Never commit** raw client data, anything derived from it (Parquet, DuckDB, reports, logs, screenshots), the Business
> Requirements Document, passwords, API keys or `.env` files. `.gitignore` and a CI check guard against this, but
> they are not a substitute for care. Only the **synthetic** data in `tests/fixtures/` may be shared.
> See [Data privacy policy](#data-privacy-policy).

## Overview and business problem

KJSL supplies water and runs the sewer network for Ujjain (about 1.1 lakh connections, 12 zones). Complaints arrive by phone, zone
office, mobile app and the Chief Minister's helpline into one register. Management builds the weekly status report by hand in Excel, and
the state regulator has queried two monthly returns because the figures did not match internal reports.

**The question the board will ask in January:** *Which zones miss the leak repair target most often, and is it getting better or worse over the twelve months (Nov 2025 to Oct 2026)?*

## Objectives

1. Load twelve monthly register exports (31,845 rows) **repeatably and auditably**: rows read = rows loaded + rows set aside, always.
2. Check every row; **never silently delete or correct** one; give each a traceable disposition and reason code.
3. Organise the data in DuckDB/Parquet, so every figure comes from one set of definitions and can be reproduced by a query.
4. Later: SLA and incident measures, the regulator return, a Streamlit dashboard and a findings report that answers the board question.

## Current development status (Week 1 foundation)

| Area | Status |
|---|---|
| Repository, Python 3.11+, CI, Docker files | ✅ done (Docker image not yet build-tested in CI) |
| Ingestion (any order, encodings, hashing, PII dropped at the boundary, skip/reprocess) | ✅ done and tested |
| Validation, corrections, deduplication, quarantine, reason codes | ✅ done and tested (codes are **proposed**) |
| DuckDB schema (9 tables), Parquet outputs, audit log, daily counts | ✅ done and tested |
| One-command CLI (`run`, `validate`, `inspect`, `init-db`) | ✅ done |
| Design document, client questions, data dictionary, decision log | ✅ drafted, awaiting review |
| **SLA measures, incidents, regulator return** | ⏳ **blocked on client decisions** (see `docs/client_questions.md`) |
| Streamlit dashboard, findings report | ⏳ planned (Week 3+) |

No SLA metric is calculated yet **on purpose**: the clock-ending event (RESOLVED vs CLOSED), holiday calendar, reopening rule and per-category targets are not confirmed.

## Technology stack

Python 3.11+, pandas, **DuckDB**, **Parquet** (PyArrow), SQL, **Pandera**, PyYAML, pytest, Ruff, Docker, GitHub Actions; Streamlit for the future dashboard. No machine learning (Release 2.0).

## Architecture

```mermaid
flowchart LR
    A[Raw CSV files] --> B[Python ingestion]
    B --> C{Validation}
    C -->|valid / corrected| D[Valid records]
    C -->|fails a rule| E[Quarantined records]
    D --> F[Pandas transformations]
    F --> G[(Parquet)]
    E --> G
    G --> H[(DuckDB warehouse)]
    H --> I[SQL measures]
    I --> J[Streamlit dashboard - future]
    I --> K[Management report - future]
```

Details: [docs/technical_design.md](docs/technical_design.md).

## Folder structure

```text
CivicPulse/
├── .github/workflows/ci.yml     # Ruff + pytest + smoke test on every push to main and pull request
├── config/settings.yaml         # paths, categories, zones, formats, business rules (with CONFIRMED / PROPOSED / OPEN status)
├── data/{raw,staging,processed}/  # git-ignored; only .gitkeep tracked (see data/README.md)
├── docs/                        # design, client questions, data dictionary, reason codes, team, decisions, BRD summary
├── sql/                         # schema.sql, daily_metrics.sql
├── scripts/                     # synthetic data and documentation generators
├── src/civicpulse/
│   ├── cli.py  config.py  logging_config.py
│   ├── ingestion/loader.py
│   ├── validation/{checks.py, reason_codes.py}
│   ├── warehouse/database.py
│   └── pipeline/{runner.py, quality_note.py}
├── tests/                       # pytest suite + synthetic fixtures (tests/fixtures/demo)
├── reports/                     # generated data-quality notes (git-ignored)
├── Dockerfile  docker-compose.yml  Makefile  pyproject.toml  requirements.txt  LICENSE
```

## Installation

Requires **Python 3.11 or later** and Git.

**Linux / macOS**
```bash
git clone <your-repository-url> CivicPulse && cd CivicPulse
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

**Windows (PowerShell)**
```powershell
git clone <your-repository-url> CivicPulse; cd CivicPulse
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope Process RemoteSigned
pip install -e ".[dev]"
```

Check: `python -m civicpulse.cli --version`. (`make install` also works where `make` is available.)

## Configuration

Settings live in [`config/settings.yaml`](config/settings.yaml): paths, accepted date formats, category spellings, zones, valid
statuses and the business rules, each tagged CONFIRMED / PROPOSED / OPEN. Optional overrides via environment variables
(copy `.env.example`; **never commit `.env`**): `CIVICPULSE_CONFIG`, `CIVICPULSE_INPUT_DIR`, `CIVICPULSE_DATABASE_FILE`, `CIVICPULSE_LOG_LEVEL`.
Next month's file should load without code changes; if a new spelling or zone appears it is reported in the quality note, and you add it to the config.

## Adding source CSV files

1. Put the monthly files in `data/raw/`, named `KJSL_complaints_YYYY_MM.csv` (for example `KJSL_complaints_2026_03.csv`), plus `KJSL_complaints_targets.csv`.
2. Do **not** `git add` them (they are ignored). Files may be added in any order.
3. To correct a month, replace that month's file and run again: it is detected by its hash and reprocessed.

## Running the pipeline

```bash
python -m civicpulse.cli inspect               # profile the files; shows no personal data
python -m civicpulse.cli validate              # dry run: checks everything, writes nothing
python -m civicpulse.cli run                   # validate, load, audit (data/raw)
python -m civicpulse.cli run --input data/raw  # explicit folder
python -m civicpulse.cli run --force           # reload months whose file is unchanged
python -m civicpulse.cli init-db               # create schema and dimensions only
```

**No client files yet?** Try the synthetic demo: `python -m civicpulse.cli run --input tests/fixtures/demo` (or `make demo`).

Exit codes: `0` ok, `1` unexpected error, `2` usage, `3` configuration, `4` no/ambiguous input files, `5` data failure (rejected file or accounting), `6` database error.

Running again is safe: unchanged months are skipped; changed files replace their month; the audit log is append-only.

## Expected outputs

| Output | Location |
|---|---|
| Console summary: per-file rows read / loaded / corrected / set aside / excluded, reason-code counts, accounting check | terminal |
| Valid records (Parquet) | `data/processed/complaints/complaints_YYYY_MM.parquet` |
| Quarantined records with reason codes | `data/processed/quarantine/quarantine_YYYY_MM.parquet` |
| Findings log | `data/processed/issues/issues_YYYY_MM.parquet` |
| DuckDB database (9 tables) | `data/processed/civicpulse.duckdb` |
| Monthly data-quality note | `reports/data_quality_YYYY-MM.md` |

Query it, for example:
```bash
python - <<'PY'
import duckdb
print(duckdb.connect("data/processed/civicpulse.duckdb", read_only=True).sql(
    "SELECT source_month, rows_read, rows_loaded, rows_set_aside FROM load_audit ORDER BY started_at").df())
PY
```

## Testing

```bash
pytest                      # whole suite (uses synthetic data only)
ruff check . && ruff format --check .
```
CI runs the same on every push to `main` and every pull request.

## Docker

```bash
docker compose build
docker compose run --rm civicpulse run     # processes ./data/raw on your machine
docker compose run --rm demo               # synthetic demo, no client data needed
```
The image contains no data or secrets; `./data`, `./reports` and `./logs` are mounted as volumes, and the container runs as a non-root user (on Linux, see the `user:` hint in `docker-compose.yml` if mounted folders are not writable).

## Data privacy policy

* Names and phone numbers (`CONSUMER`, `MOBILE`) are **dropped when a file is read**. They never reach Parquet, DuckDB, logs, reports or the dashboard.
* Raw files are read-only and stay out of version control; so does everything generated from them.
* The pipeline logs row identifiers (for example `2026-03-000123`), never row contents.
* Tests and demos use synthetic, obviously fake data. Free-text `LOCALITY` is kept; whether it may appear in reports is a client question.
* If you find personal data in the repository, tell the project lead immediately and do not just delete the file (it stays in Git history).

## Documentation

[Technical design](docs/technical_design.md) · [Client questions](docs/client_questions.md) · [Data dictionary](docs/data_dictionary.md) · [Reason codes](docs/validation_reason_codes.md) · [Team workstreams](docs/team_responsibilities.md) · [Decision log](docs/decision_log.md) · [BRD summary](docs/business_requirements_summary.md)

## Future plans

Week 2: confirmed measures (time to resolve, within-time share, backlog, overdue list), incidents, regulator return.
Week 3+: Streamlit dashboard (filters, ranked zones, trends, mobile overdue list for zone engineers) and the findings report.
Release 2.0: forecasting.

## Licence

MIT for the source code (see [LICENSE](LICENSE)). The licence gives no rights to client data.
