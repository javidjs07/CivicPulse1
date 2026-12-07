# data/

> **WARNING: CONFIDENTIAL.** This repository is **public**. Real client files, and anything derived
> from them, must never be committed.

| Folder | Contents | In Git? |
|---|---|---|
| `raw/` | Monthly exports (`KJSL_complaints_YYYY_MM.csv`) and the targets file, **as received, never edited**. | Only `.gitkeep` |
| `staging/` | Temporary files written during a run, then moved. | Only `.gitkeep` |
| `processed/` | Parquet (`complaints/`, `quarantine/`, `issues/`) and the DuckDB database. | Only `.gitkeep` |

`.gitignore` blocks everything else in these folders, as well as `*.csv`, `*.parquet`, `*.duckdb`, `*.zip`, `*.pdf` and `.env`
outside of the synthetic fixtures. A CI step fails if such a file is tracked.

## Adding source files
1. Copy the twelve monthly CSVs and the targets file into `data/raw/` (locally; do not `git add` them).
2. File names must end in `YYYY_MM.csv`, for example `KJSL_complaints_2026_03.csv`.
3. Run `python -m civicpulse.cli inspect`, then `python -m civicpulse.cli run`.

Do not post screenshots or logs of raw rows in issues or pull requests: they contain names and phone numbers.
No synthetic or real personal data should ever be needed to report a bug; use row ids (`2026-03-000123`).

Synthetic demonstration data lives in `tests/fixtures/demo/` and is safe to share.
