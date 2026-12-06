"""Shared test helpers: fake Claude answers, golden answers, and a stand-in sandbox."""

import json

from make_samples import EMAILS_DIR

from app.categories.loader import load_categories
from app.config import REPO_ROOT
from app.llm.fake import FakeLLM
from app.llm.schemas import CLARIFY_TOOL, CLASSIFY_TOOL, EXTRACT_TOOL
from app.models.reports import SandboxReport
from app.sql.builder import SqlBuildError, build_script, expected_row_count
from app.sql.checks import run_static_checks
from app.sql.verify import ScriptResult

CATEGORIES = load_categories()


def sample(email_id: str):
    path = next(p for p in EMAILS_DIR.glob(f"{email_id}_*") if p.suffix == ".eml")
    return path.name, path.read_bytes()


def golden(email_id: str) -> dict:
    return json.loads((REPO_ROOT / "data" / "expected" / f"{email_id}.json").read_text("utf-8"))


def entry(value, confidence=0.97):
    return {"value": value, "confidence": confidence, "source": "image:1"}


def extraction_answer(email_id: str) -> dict:
    expected = golden(email_id)
    return {
        "shared": {k: entry(v) for k, v in expected["shared"].items()},
        "records": [{k: entry(v) for k, v in r.items()} for r in expected["records"]],
        "ai_directed_text": [],
    }


def classification_answer(category="chargeback_status_update", confidence=0.98):
    return {
        "category": category,
        "confidence": confidence,
        "explanation": "e",
        "ai_directed_text": [],
    }


CLARIFY_ANSWER = {"subject": "More information needed", "body": "Please send the case IDs."}


def fake_llm(email_id: str, *, clarify=0) -> FakeLLM:
    expected = golden(email_id)
    category = expected["category"]
    answers = {CLASSIFY_TOOL: [classification_answer(category)]}
    if category != "unknown":
        answers[EXTRACT_TOOL] = [extraction_answer(email_id)]
    answers[CLARIFY_TOOL] = [CLARIFY_ANSWER] * (clarify + (category == "unknown"))
    return FakeLLM(answers)


def offline_prepare(category, extracted, run_id, *, settings=None, passes=True) -> ScriptResult:
    """The real builder and checker, with a stand-in for the sandbox database."""
    try:
        sql = build_script(category, extracted, run_id)
    except SqlBuildError as error:
        return ScriptResult(build_problems=list(error.problems))
    rows = expected_row_count(category, extracted)
    static = run_static_checks(sql, category, run_id=run_id, expected_rows=rows)
    if not static.passed:
        return ScriptResult(sql=sql, static_report=static)
    sandbox = SandboxReport(
        sql_sha256=static.sql_sha256,
        expected_rows=rows,
        actual_rows=rows if passes else 0,
        error=None if passes else "stand-in failure",
    )
    return ScriptResult(sql=sql, static_report=static, sandbox_report=sandbox)


class InlineExecutor:
    """Runs submitted work at once on the calling thread, so tests need no waiting."""

    def __init__(self):
        self.jobs = 0

    def submit(self, function, *args, **kwargs):
        from concurrent.futures import Future

        self.jobs += 1
        future: Future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as error:  # a background job that fails must not break the caller
            future.set_exception(error)
        return future

    def shutdown(self, *args, **kwargs):
        pass


class FakeNotifier:
    """Records what would be sent to Teams."""

    enabled = True

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []

    def send(self, kind, summary):
        self.sent.append((kind, summary))
        return True
