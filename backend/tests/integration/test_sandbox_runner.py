"""The sandbox runner against the real sandbox database. Run: python -m pytest -m db

Every run ends in a rollback; a second connection proves the data is unchanged.
"""

import json

import psycopg
import pytest

from app.categories.loader import load_categories
from app.config import REPO_ROOT, Settings, get_settings
from app.db.sandbox import SandboxRefused, run_in_sandbox
from app.models.fields import ExtractedData, FieldValue
from app.models.reports import StaticReport, sql_digest
from app.sql.builder import build_script
from app.sql.checks import run_static_checks

pytestmark = pytest.mark.db

CATEGORY = load_categories()["chargeback_status_update"]
RUN = "run-1"


def extracted(email_id: str) -> ExtractedData:
    expected = json.loads((REPO_ROOT / "data" / "expected" / f"{email_id}.json").read_text("utf-8"))
    fv = lambda v: FieldValue(value=v, confidence=1.0, source="reviewer")  # noqa: E731
    return ExtractedData(
        shared={k: fv(v) for k, v in expected["shared"].items()},
        records=[{k: fv(v) for k, v in record.items()} for record in expected["records"]],
    )


def prepare(sql: str, rows: int):
    report = run_static_checks(sql, CATEGORY, run_id=RUN, expected_rows=rows)
    return report


def run(sql: str, rows: int, **kwargs):
    return run_in_sandbox(sql, prepare(sql, rows), CATEGORY, rows, **kwargs)


def snapshot() -> list[tuple]:
    s = get_settings()
    with psycopg.connect(
        host=s.sandbox_db_host,
        port=s.sandbox_db_port,
        dbname=s.sandbox_db_name,
        user=s.sandbox_db_user,
        password=s.sandbox_db_password.get_secret_value(),
        connect_timeout=5,
    ) as conn:
        return conn.execute("SELECT * FROM ops.chargebacks ORDER BY case_id").fetchall()


@pytest.fixture
def unchanged():
    before = snapshot()
    yield
    assert snapshot() == before, "the sandbox data changed"


@pytest.mark.parametrize("email_id, rows", [("E01", 1), ("E02", 3), ("E04", None), ("E05", None)])
def test_the_golden_scripts_pass_with_the_expected_rows(unchanged, email_id, rows):
    data = extracted(email_id)
    rows = rows or len(data.records)
    report = run(build_script(CATEGORY, data, RUN), rows)

    assert report.error is None and report.passed
    assert report.actual_rows == rows
    assert len(report.before) == len(report.after) == rows


def test_the_before_and_after_rows_show_the_change(unchanged):
    report = run(build_script(CATEGORY, extracted("E01"), RUN), 1)

    before, after = report.before[0], report.after[0]
    assert (before["case_id"], before["status"], before["amount"]) == (
        "CB-104501",
        "REPRESENTMENT",
        "249.99",
    )
    assert after["status"] == "WON" and after["status_reason"] == "WON_ON_REPRESENTMENT"
    assert after["updated_at"] != before["updated_at"]
    assert after["case_id"] == before["case_id"] and after["amount"] == before["amount"]


def mismatched(**changes) -> str:
    data = extracted("E01")
    for name, value in changes.items():
        data.records[0][name] = FieldValue(value=value, confidence=1.0, source="reviewer")
    return build_script(CATEGORY, data, RUN)


def test_a_look_alike_row_with_another_rows_guards_touches_nothing(unchanged):
    # CB-104278 is a real OPEN row; the guards belong to CB-104218. A misread ID must not match.
    data = extracted("E02")
    data.records = [data.records[1]]
    data.records[0]["case_id"] = FieldValue(value="CB-104278", confidence=1.0, source="reviewer")

    report = run(build_script(CATEGORY, data, RUN), 1)

    assert not report.passed and report.actual_rows == 0
    assert "did not change exactly one row" in report.error


@pytest.mark.parametrize(
    "changes",
    [
        {"merchant_id": "MRC-000099"},
        {"amount": "1.00"},
        {"current_status": "WON"},
        {"case_id": "CB-999999"},
    ],
)
def test_a_wrong_guard_or_unknown_case_changes_nothing(unchanged, changes):
    report = run(mismatched(**changes), 1)

    assert not report.passed and report.actual_rows == 0


def test_an_unchecked_script_is_refused_and_nothing_runs(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN)

    with pytest.raises(SandboxRefused):
        run_in_sandbox(sql, StaticReport(sql_sha256=sql_digest(sql)), CATEGORY, 1)


def test_a_script_changed_after_checking_is_refused(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN)
    report = prepare(sql, 1)

    with pytest.raises(SandboxRefused):
        run_in_sandbox(sql.replace("'WON'", "'LOST'"), report, CATEGORY, 1)


def test_a_script_that_failed_the_checks_is_refused(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN).replace("ROLLBACK;", "COMMIT;")

    with pytest.raises(SandboxRefused):
        run(sql, 1)


def test_commit_is_never_called(unchanged, monkeypatch):
    calls = []
    monkeypatch.setattr(psycopg.Connection, "commit", lambda self: calls.append("commit"))
    monkeypatch.setattr(psycopg.Connection, "__exit__", lambda *a: calls.append("exit"))

    report = run(build_script(CATEGORY, extracted("E02"), RUN), 3)

    assert report.passed and calls == []


def test_a_script_cannot_commit_even_with_a_commit_in_the_text(unchanged):
    # A COMMIT never passes the checks, and the runner would not send it anyway
    sql = build_script(CATEGORY, extracted("E01"), RUN).replace("ROLLBACK;", "COMMIT;")

    with pytest.raises(SandboxRefused):
        run(sql, 1)


def test_a_database_without_the_marker_is_refused_before_anything_runs(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN)

    result = run(sql, 1, marker="some other database")

    assert result.error.startswith("Refused") and result.actual_rows == 0


def test_a_login_that_is_not_the_configured_one_is_refused(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN)
    base = get_settings()
    other = Settings(
        sandbox_db_user=base.sandbox_db_user,
        sandbox_db_password=base.sandbox_db_password,
        sandbox_db_name=base.sandbox_db_name,
    )
    object.__setattr__(other, "sandbox_db_user", "someone_else")

    result = run(sql, 1, settings=other)

    # Either the server refuses the login or the identity check does; nothing ran
    assert not result.passed and result.actual_rows == 0


def test_an_unreachable_database_fails_safely():
    sql = build_script(CATEGORY, extracted("E01"), RUN)
    unreachable = Settings(sandbox_db_port=1)

    result = run(sql, 1, settings=unreachable)

    assert result.error == "The sandbox database could not be reached."
    assert not result.passed and result.actual_rows == 0


def test_the_report_never_contains_the_script(unchanged):
    sql = build_script(CATEGORY, extracted("E01"), RUN)

    report = run(sql, 1, marker="x")

    assert "UPDATE" not in report.model_dump_json()
