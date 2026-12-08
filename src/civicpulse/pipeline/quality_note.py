"""Monthly data-quality note (BRD R7): counts by reason code with example row ids.

Examples are row identifiers (``<month>-<row number>``), never personal data.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from civicpulse.validation import reason_codes as rc


def build_note(
    source_month: str,
    source_file: str,
    rows: dict[str, int],
    issues: pd.DataFrame,
    warnings: list[str],
) -> str:
    """Render the note as Markdown."""
    lines = [
        f"# Data quality note: {source_month}",
        "",
        f"Source file: `{source_file}`. Reason codes are PROPOSED technical codes "
        "(see docs/validation_reason_codes.md).",
        "",
        "| Measure | Rows |",
        "|---|---:|",
        f"| Rows read | {rows['read']} |",
        f"| Rows loaded | {rows['loaded']} |",
        f"| of which loaded with corrections | {rows['corrected']} |",
        f"| of which excluded from measures | {rows['excluded']} |",
        f"| Rows set aside | {rows['aside']} |",
        "",
    ]
    if warnings:
        lines += ["## File-level warnings", "", *[f"- {w}" for w in warnings], ""]
    lines += [
        "## Findings by reason code",
        "",
        "| Code | Effect | Rows | Example row ids |",
        "|---|---|---:|---|",
    ]
    if issues.empty:
        lines.append("| (none) | | 0 | |")
    else:
        for code, grp in issues.groupby("reason_code"):
            spec = rc.get(str(code))
            examples = ", ".join(f"`{r}`" for r in grp["row_id"].dropna().head(3)) or "-"
            lines.append(f"| `{code}` | {spec.effect} | {grp['issue_id'].nunique()} | {examples} |")
    return "\n".join(lines) + "\n"


def write_note(reports_dir: Path, source_month: str, text: str) -> Path:
    """Write the note to ``reports/data_quality_<month>.md``."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"data_quality_{source_month}.md"
    path.write_text(text, encoding="utf-8")
    return path
