"""The reason-code catalogue is complete, consistent, and in sync with its documentation."""

from __future__ import annotations

from pathlib import Path

import pytest

from civicpulse.ingestion.loader import read_source_file
from civicpulse.validation import reason_codes as rc
from civicpulse.validation.checks import run_checks

PROPOSED_BY_BRIEF = [
    "MISSING_REQUIRED_VALUE",
    "INVALID_DATE_FORMAT",
    "CLOSE_BEFORE_REGISTERED",
    "UNKNOWN_COMPLAINT_CATEGORY",
    "UNKNOWN_ZONE",
    "INVALID_STATUS",
    "INVALID_RECORD_STRUCTURE",
]
DOC = Path(__file__).resolve().parents[1] / "docs" / "validation_reason_codes.md"


@pytest.mark.parametrize("code", PROPOSED_BY_BRIEF)
def test_proposed_codes_exist_and_set_rows_aside(code):
    assert rc.get(code).effect is rc.Effect.SET_ASIDE
    assert rc.get(code).severity is rc.Severity.ERROR


def test_every_code_is_fully_documented():
    for entry in rc.CATALOGUE.values():
        assert entry.description and entry.rule and entry.suggested_action and entry.origin
        assert entry.code == entry.code.upper()


def test_catalogue_codes_are_unique():
    assert len(rc.CATALOGUE) == len(set(rc.CATALOGUE))


def test_documentation_lists_every_code_and_the_table_is_current():
    text = DOC.read_text(encoding="utf-8")
    assert all(f"`{code}`" in text for code in rc.CATALOGUE)
    assert rc.to_markdown() in text, (
        "docs/validation_reason_codes.md is stale; regenerate it from to_markdown()"
    )
    assert "PROPOSED" in text


def test_every_code_emitted_by_the_checks_is_in_the_catalogue(settings, sample_source):
    result = run_checks(read_source_file(sample_source, settings), settings)
    assert set(result.issues["reason_code"]) <= set(rc.CATALOGUE)
    assert set(result.issues["severity"]) <= {s.value for s in rc.Severity}
    assert set(result.issues["effect"]) <= {e.value for e in rc.Effect}


def test_every_set_aside_row_has_only_set_aside_codes(settings, sample_source):
    q = run_checks(read_source_file(sample_source, settings), settings).quarantine
    allowed = set(rc.codes_with_effect(rc.Effect.SET_ASIDE))
    for codes in q["reason_codes"]:
        assert set(codes.split(";")) <= allowed


def test_sample_fixture_exercises_every_row_level_set_aside_code(settings, sample_source):
    result = run_checks(read_source_file(sample_source, settings), settings)
    seen = set(result.issues["reason_code"])
    assert set(rc.codes_with_effect(rc.Effect.SET_ASIDE)) <= seen
