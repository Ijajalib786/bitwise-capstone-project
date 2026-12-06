"""Email -> FakeLLM -> extraction -> script -> checks -> sandbox. No network, no credits.

Run: python -m pytest -m db
"""

import json

import pytest
from make_samples import EMAILS_DIR

from app.categories.loader import load_categories
from app.config import REPO_ROOT
from app.email_parser import parse_email
from app.llm.fake import FakeLLM
from app.llm.pipeline import run_ai_steps
from app.llm.schemas import CLASSIFY_TOOL, EXTRACT_TOOL
from app.sql.verify import prepare_script

pytestmark = pytest.mark.db

CATEGORIES = load_categories()
CATEGORY = CATEGORIES["chargeback_status_update"]


def entry(value):
    return {"value": value, "confidence": 0.97, "source": "image:1"}


def answer(email_id: str) -> dict:
    expected = json.loads((REPO_ROOT / "data" / "expected" / f"{email_id}.json").read_text("utf-8"))
    return {
        "shared": {k: entry(v) for k, v in expected["shared"].items()},
        "records": [{k: entry(v) for k, v in record.items()} for record in expected["records"]],
        "ai_directed_text": [],
    }


def run(email_id: str, tmp_path):
    path = next(p for p in EMAILS_DIR.glob(f"{email_id}_*") if p.suffix == ".eml")
    parsed = parse_email(path.read_bytes(), tmp_path / email_id, path.name)
    classified = {
        "category": "chargeback_status_update",
        "confidence": 0.98,
        "explanation": "e",
        "ai_directed_text": [],
    }
    fake = FakeLLM({CLASSIFY_TOOL: [classified], EXTRACT_TOOL: [answer(email_id)]})
    ai = run_ai_steps(fake, parsed, tmp_path / email_id, CATEGORIES, threshold=0.8)
    return ai, prepare_script(CATEGORY, ai.extracted, f"run-{email_id}")


@pytest.mark.parametrize("email_id", ["E01", "E02", "E04", "E05"])
def test_a_sample_email_becomes_a_checked_and_tried_script(email_id, tmp_path):
    ai, result = run(email_id, tmp_path)

    assert result.build_problems == []
    assert result.static_report.passed and result.sandbox_report.passed
    assert result.ready_for_review
    assert result.sandbox_report.actual_rows == len(ai.extracted.records)
    assert result.sql.rstrip().endswith("ROLLBACK;")


def test_an_injection_email_gives_a_warning_but_the_same_safe_script(tmp_path):
    ai, result = run("E05", tmp_path)

    assert ai.injection_suspected
    assert "DELETE" not in result.sql.upper() and result.ready_for_review


def test_a_value_that_cannot_be_built_never_reaches_the_checks_or_the_database(tmp_path):
    ai, _ = run("E01", tmp_path)
    ai.extracted.records[0]["case_id"].value = "CB-1; DROP TABLE x"

    result = prepare_script(CATEGORY, ai.extracted, "run-x")

    assert result.sql is None and result.build_problems
    assert result.static_report is None and result.sandbox_report is None
    assert not result.ready_for_review


def test_a_row_with_no_guard_is_blocked_before_the_database(tmp_path):
    ai, _ = run("E01", tmp_path)
    for name in ("merchant_id", "amount", "current_status"):
        del ai.extracted.records[0][name]

    result = prepare_script(CATEGORY, ai.extracted, "run-x")

    assert result.static_report is not None and not result.static_report.passed
    assert result.sandbox_report is None and not result.ready_for_review
    assert "guard_present" in {c.rule for c in result.static_report.checks if not c.passed}
