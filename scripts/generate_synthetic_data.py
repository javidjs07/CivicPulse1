"""Generate the SYNTHETIC demo dataset in tests/fixtures/demo/.

Every value is fabricated with a fixed random seed. Names and phone numbers are obviously
fake. Messiness mirrors the problem *types* described in the BRD (several date formats,
spelling variants, blank zones, duplicates, TEST and billing rows, close-before-open rows).
March is generated with timestamps shifted 6 hours earlier to exercise the file-level
anomaly detector. This script contains no client data.

Usage: python scripts/generate_synthetic_data.py
"""

from __future__ import annotations

import calendar
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "demo"
CATEGORY_SPELLINGS = {
    "LEAKAGE": ["LEAKAGE", "LEAKAGE", "Leakage", "Leak", "LEAKAGE.", "Leakage - Main Line"],
    "NO WATER": ["NO WATER", "No Water", "No supply", "NO WATER SUPPLY"],
    "LOW PRESSURE": ["LOW PRESSURE", "Low Pressure", "LOW PR."],
    "SEWER OVERFLOW": ["SEWER OVERFLOW", "Sewer Overflow", "SEWERAGE OVERFLOW", "Chamber overflow"],
    "CONTAMINATED WATER": ["CONTAMINATED WATER"],
    "METER FAULT": ["METER FAULT"],
    "BILLING": ["BILLING"],
}
WEIGHTS = {
    "LEAKAGE": 30,
    "NO WATER": 24,
    "LOW PRESSURE": 14,
    "SEWER OVERFLOW": 12,
    "CONTAMINATED WATER": 6,
    "METER FAULT": 4,
    "BILLING": 10,
}
LOCALITIES = [
    "Rishi Nagar",
    "Dewas Road",
    "Indore Road",
    "Mahakal Marg",
    "Freeganj",
    "freeganj",
    "Nanakheda",
    "Nana kheda",
]
SOURCES = ["APP", "PHONE", "ZONE OFFICE", "CM HELPLINE"]
ZONES = [str(n) for n in range(1, 13)]


def zone_text(rng: random.Random, number: str) -> str:
    return rng.choice(
        [
            f"ZONE {number}",
            f"ZONE {number}",
            f"Zone {number}",
            f"Z-{int(number):02d}",
            f"ZONE-{number}",
        ]
    )


def fmt(rng_choice: int, when: datetime) -> str:
    if rng_choice == 0:
        return when.strftime("%d-%m-%Y %H:%M")
    if rng_choice == 1:
        return when.strftime("%d/%m/%y %I:%M %p")
    return when.strftime("%Y-%m-%dT%H:%M:%S")


def month_rows(
    year: int, month: int, count: int, rng: random.Random, shift_hours: int
) -> list[list[str]]:
    days = calendar.monthrange(year, month)[1]
    rows: list[list[str]] = []
    for i in range(1, count + 1):
        day = rng.randint(1, days)
        hour = 9 if rng.random() < 0.3 else rng.randint(7, 20)
        reg = datetime(year, month, day, hour, rng.randint(0, 59)) - timedelta(hours=shift_hours)
        category = rng.choices(list(WEIGHTS), weights=list(WEIGHTS.values()))[0]
        status = rng.choices(
            ["CLOSED", "RESOLVED", "OPEN", "IN PROGRESS"], weights=[70, 8, 12, 10]
        )[0]
        close = ""
        resolved = ""
        style = rng.randint(0, 2)
        if status in {"CLOSED", "RESOLVED"}:
            closed_at = reg + timedelta(hours=rng.expovariate(1 / 30) + 0.5)
            close = fmt(style, closed_at)
            if month >= 2:
                resolved = (closed_at - timedelta(hours=72)).strftime("%d-%m-%Y %H:%M")
        zone = "" if rng.random() < 0.04 else zone_text(rng, rng.choice(ZONES))
        rows.append(
            [
                f"KJ{month:02d}{i:04d}",
                fmt(style, reg),
                close,
                rng.choice(CATEGORY_SPELLINGS[category]),
                zone,
                status if rng.random() > 0.1 else status.lower(),
                rng.choice(SOURCES),
                f"SYNTH CONSUMER {year % 100:02d}{month:02d}{i:03d}",
                f"90{month:02d}{i:06d}",
                rng.choice(LOCALITIES),
                resolved,
            ]
        )
    # deliberate defects
    rows.append(
        [*rows[0][:3], rows[0][3], rows[0][4], rows[0][5], "PHONE", *rows[0][7:]]
    )  # channel duplicate
    test = list(rows[1])
    test[0] = f"KJ9{month:02d}001"
    test[3] = "TEST"
    rows.append(test)
    bad = list(rows[2])
    bad[0] = f"KJ9{month:02d}002"
    bad[1] = "2026-02-30T10:00:00"
    rows.append(bad)
    inverted = list(rows[3])
    inverted[0] = f"KJ9{month:02d}003"
    inverted[2] = "01-01-2020 10:00"
    inverted[5] = "CLOSED"
    rows.append(inverted)
    unknown_zone = list(rows[4])
    unknown_zone[0] = f"KJ9{month:02d}004"
    unknown_zone[4] = "ZONE 77"
    rows.append(unknown_zone)
    return rows


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    header = [
        "COMP_NO",
        "REG_DT",
        "CLOSE_DT",
        "COMP_TYPE",
        "ZONE",
        "STATUS",
        "SOURCE",
        "CONSUMER",
        "MOBILE",
        "LOCALITY",
        "RESOLVED_DT",
    ]
    for index, (month, shift) in enumerate([(1, 0), (2, 0), (3, 6)]):
        rng = random.Random(2026 + index)
        rows = month_rows(2026, month, 120 + 20 * index, rng, shift)
        with (OUT / f"SAMPLE_complaints_2026_{month:02d}.csv").open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
    with (OUT / "KJSL_complaints_targets.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["COMP_TYPE", "TIME_ALLOWED_HRS", "CLOCK"])
        # SYNTHETIC values for demonstration only; they are NOT the client's contractual targets.
        writer.writerows(
            [
                ["LEAKAGE", 20, "WORKING"],
                ["NO WATER", 10, "24X7"],
                ["LOW PRESSURE", 40, "WORKING"],
                ["SEWER OVERFLOW", 6, "24X7"],
                ["CONTAMINATED WATER", 20, "24X7"],
                ["METER FAULT", 60, "WORKING"],
            ]
        )


if __name__ == "__main__":
    main()
