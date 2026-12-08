"""Regenerate docs/data_dictionary.md; the warehouse section is read from the live schema.

Usage: python scripts/generate_data_dictionary.py
"""

import tempfile
from pathlib import Path

import duckdb

from civicpulse.config import load_settings
from civicpulse.warehouse.database import TABLES, Warehouse

ROOT = Path(__file__).resolve().parents[1]

PURPOSE = {
    "dim_categories": "Complaint categories with target hours and clock type (from the targets file). Lets measures join once instead of hard-coding categories.",
    "dim_zones": "Service zones including `UNALLOCATED`; maps sub-zones 7A/7B to a reporting zone. PROPOSED roll-up pending client confirmation.",
    "dim_calendar": "One row per date for daily analysis; working-day flag follows Mon-Sat. Public holidays are NULL until the client supplies the list.",
    "load_audit": "Append-only run log: file, rows read/loaded/set aside, duration, timestamps (BRD R3). Also records skipped and failed loads.",
    "fact_incidents": "Grouped complaints (burst mains). Schema only in Week 1; populated once the client settles the grouping and resolution rules (BRD R15-R17, open point 2).",
    "fact_complaints": "One row per loaded source row, including TEST, billing and duplicate entries (flagged by `measure_scope`) so every loaded row stays traceable. Personal data is not stored.",
    "fact_daily_complaints": "Daily opened / closed / open-at-end-of-day counts by category and zone (BRD R9). Counts only; closing basis is PROVISIONAL (CLOSE_DT).",
    "quarantined_rows": "Rows set aside with reason codes and non-personal raw values, so the regulator's possible request for excluded rows can be answered (BRD R5). Added beyond the 8 proposed tables.",
    "data_quality_issues": "Every row- and file-level finding with its reason code, severity and effect; feeds the monthly data-quality note (BRD R7).",
}

SOURCE = """| Column | Meaning | Observed in the files received | Handling |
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
"""


def table_section(db: Path) -> str:
    con = duckdb.connect(str(db), read_only=True)
    pk = {
        (t, c)
        for t, cols in con.execute(
            "SELECT table_name, constraint_column_names FROM duckdb_constraints() WHERE constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        for c in cols
    }
    fks: dict[str, list[str]] = {}
    for t, cols, ref in con.execute(
        "SELECT table_name, constraint_column_names, referenced_table FROM duckdb_constraints() WHERE constraint_type = 'FOREIGN KEY'"
    ).fetchall():
        fks.setdefault(t, []).append(f"`{', '.join(cols)}` -> `{ref}`")
    out: list[str] = []
    for table in TABLES:
        out += [f"### `{table}`", "", PURPOSE[table], ""]
        out += ["| Column | Type | Nullable | Key |", "|---|---|---|---|"]
        for name, dtype, nullable in con.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_name = ? ORDER BY ordinal_position",
            [table],
        ).fetchall():
            key = "PK" if (table, name) in pk else ""
            out.append(f"| `{name}` | {dtype} | {'yes' if nullable == 'YES' else 'no'} | {key} |")
        if table in fks:
            out += ["", "Foreign keys: " + "; ".join(fks[table]) + "."]
        out.append("")
    return "\n".join(out)


def main() -> None:
    settings = load_settings(project_root=ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "doc.duckdb"
        with Warehouse(settings, db) as wh:
            wh.init_schema()
        tables = table_section(db)
    text = f"""# Data dictionary

> **Status: PROPOSED.** Column handling and table design are the project team's proposals,
> validated against the structure of the files received, and subject to client confirmation.
> The warehouse section is generated from `sql/schema.sql` by
> `scripts/generate_data_dictionary.py`. Do not edit it by hand.

## 1. Source columns (monthly complaint-register exports)

All twelve files received share the same 11-column layout, UTF-8 encoding and comma delimiter.
The pipeline does not assume this: encoding, delimiter, column order and header case are detected
per file, and `RESOLVED_DT` is optional.

{SOURCE}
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

{tables}
## 5. Index and query-optimisation notes

* Primary keys carry DuckDB's automatic indexes. No secondary indexes are created: at the
  expected size (about 32,000 rows per year) full scans over column storage are fast, and extra
  indexes would slow bulk loads.
* Rows are inserted in registration order, so DuckDB's min/max zone maps prune date-range scans.
* `fact_daily_complaints` is pre-aggregated so dashboard filters answer from a small table.
* Parquet files (`data/processed/complaints/`, `quarantine/`, `issues/`) are the portable copy of
  the data; DuckDB tables are loaded from the same frames in one transaction per month.
"""
    (ROOT / "docs" / "data_dictionary.md").write_text(text, encoding="utf-8")
    print("wrote docs/data_dictionary.md")


if __name__ == "__main__":
    main()
