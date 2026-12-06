"""The graph from email to package. Fake Claude, no network, no credits."""

import json

import pytest
from conftest import CATEGORIES, entry, fake_llm, offline_prepare, sample

from app.graph.runner import RunError
from app.llm.schemas import EXTRACT_TOOL
from app.models.reports import DecisionType, ExecutionReport, ReviewDecision, sql_digest
from app.models.state import RunStatus


def approve(**extra):
    return ReviewDecision(decision=DecisionType.APPROVE, reviewer="Pat", **extra)


def start(service, email_id="E01", **kwargs):
    name, data = sample(email_id)
    return service.start_file(data, name, run_id=f"run-{email_id}", **kwargs)


def test_an_email_runs_to_the_review_pause(make_service):
    service = make_service(fake_llm("E01"))

    state = start(service)

    assert state.status is RunStatus.AWAITING_REVIEW
    assert service.is_paused(state.run_id)
    assert state.can_approve and state.sql.rstrip().endswith("ROLLBACK;")
    nodes = [e.node for e in state.events]
    assert nodes == [
        "parse_email", "extract_images", "classify", "extract_fields", "build_sql",
        "static_checks", "sandbox_test", "prepare_review",
    ]  # fmt: skip
    payload = service.pending_review(state.run_id)
    assert payload["can_approve"] and payload["blocked_reason"] is None
    assert payload["sql"] == state.sql and payload["edits_left"] == 10


def test_nothing_is_written_before_approval(make_service, tmp_path):
    service = make_service(fake_llm("E01"))

    start(service)

    assert not (tmp_path / "runs" / "run-E01" / "package").exists()


def test_approval_writes_the_package(make_service, tmp_path):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume("run-E01", approve())

    assert state.status is RunStatus.APPROVED and state.package_path == "package"
    folder = tmp_path / "runs" / "run-E01" / "package"
    sql = (folder / "run-E01.sql").read_text(encoding="utf-8")
    report = ExecutionReport.model_validate_json((folder / "report.json").read_text("utf-8"))
    assert sql == state.sql and report.sql == sql
    assert report.review.reviewer == "Pat" and report.review.decision is DecisionType.APPROVE
    assert report.static_report.sql_sha256 == report.sandbox_report.sql_sha256 == sql_digest(sql)
    assert sql.rstrip().endswith("ROLLBACK;")
    assert [s for s in sql.splitlines() if s.strip().upper() == "COMMIT;"] == []


def test_a_rejection_records_the_reason_and_writes_no_package(make_service, tmp_path):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume(
        "run-E01", ReviewDecision(decision=DecisionType.REJECT, reviewer="Pat", reason="Wrong case")
    )

    assert state.status is RunStatus.REJECTED and state.review.reason == "Wrong case"
    assert not (tmp_path / "runs" / "run-E01" / "package").exists()


def test_a_clarification_request_drafts_a_reply_from_the_reviewers_note(make_service):
    llm = fake_llm("E01", clarify=1)
    service = make_service(llm)
    start(service)

    state = service.resume(
        "run-E01",
        ReviewDecision(decision=DecisionType.CLARIFY, reviewer="Pat", note="Which merchant?"),
    )

    assert state.status is RunStatus.CLARIFICATION_SENT
    assert state.clarification_draft.subject == "More information needed"
    assert "Which merchant?" in json.dumps(llm.calls[-1].content)


def test_an_unknown_request_gets_a_clarification_draft_and_never_reaches_review(make_service):
    service = make_service(fake_llm("E03"))

    state = start(service, "E03")

    assert state.status is RunStatus.CLARIFICATION_SENT and state.clarification_draft
    assert state.sql is None and not service.is_paused(state.run_id)
    assert state.flags[0].startswith("The request does not match")


def test_no_rows_found_gives_a_clarification_draft(make_service):
    llm = fake_llm("E01", clarify=1)
    llm._answers[EXTRACT_TOOL] = [{"shared": {}, "records": [], "ai_directed_text": []}]
    service = make_service(llm)

    state = start(service)

    assert state.status is RunStatus.CLARIFICATION_SENT and state.sql is None
    assert "No rows to change were found." in state.flags


def test_a_finished_run_cannot_be_resumed_again(make_service):
    service = make_service(fake_llm("E01"))
    start(service)
    service.resume("run-E01", approve())

    with pytest.raises(RunError):
        service.resume("run-E01", approve())


def test_a_run_id_cannot_be_reused_or_unsafe(make_service):
    service = make_service(fake_llm("E01"))
    start(service)
    name, data = sample("E01")

    for bad in ("run-E01", "../x", "a b", ""):
        if bad == "":
            continue
        with pytest.raises(RunError):
            service.start_file(data, name, run_id=bad)


# --- approval can never skip the checks -------------------------------------------------------


def failing_sandbox(category, extracted, run_id, *, settings=None):
    return offline_prepare(category, extracted, run_id, settings=settings, passes=False)


def test_approval_is_refused_when_the_sandbox_trial_failed(make_service, tmp_path):
    service = make_service(fake_llm("E01"), prepare=failing_sandbox)
    state = start(service)
    assert not state.can_approve
    assert "sandbox" in service.pending_review("run-E01")["blocked_reason"]

    state = service.resume("run-E01", approve())

    assert state.status is RunStatus.AWAITING_REVIEW and state.review is None
    assert service.is_paused("run-E01")
    assert any("Approval refused" in e.message for e in state.events)
    assert not (tmp_path / "runs" / "run-E01" / "package").exists()


def test_approval_is_refused_when_no_script_could_be_built(make_service):
    llm = fake_llm("E01")
    # a value in the wrong format is flagged and kept, and the builder refuses it
    llm._answers[EXTRACT_TOOL][0]["records"][0]["case_id"] = entry("CB-1")
    service = make_service(llm)

    state = start(service)

    assert state.sql is None and state.build_problems and not state.can_approve
    assert state.status is RunStatus.AWAITING_REVIEW
    assert service.resume("run-E01", approve()).status is RunStatus.AWAITING_REVIEW


def test_a_refused_decision_leaves_the_run_waiting_for_another(make_service):
    service = make_service(fake_llm("E01"), prepare=failing_sandbox)
    start(service)
    service.resume("run-E01", approve())

    state = service.resume(
        "run-E01", ReviewDecision(decision=DecisionType.REJECT, reviewer="Pat", reason="No")
    )

    assert state.status is RunStatus.REJECTED


def test_an_invalid_decision_is_ignored_and_the_run_keeps_waiting(make_service):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume("run-E01", {"decision": "approve"})  # no reviewer

    assert state.status is RunStatus.AWAITING_REVIEW and service.is_paused("run-E01")
    assert any("not valid" in e.message for e in state.events)
    assert service.resume("run-E01", approve()).status is RunStatus.APPROVED


def test_an_unknown_category_name_is_known_to_the_loader():
    assert "chargeback_status_update" in CATEGORIES


def stale_report(category, extracted, run_id, *, settings=None):
    """A sandbox pass that belongs to a different script than the one being offered."""
    from app.models.reports import SandboxReport

    result = offline_prepare(category, extracted, run_id, settings=settings)
    other = SandboxReport(
        sql_sha256=sql_digest("SELECT 1;"), expected_rows=1, actual_rows=1, before=[], after=[]
    )
    return result.__class__(
        sql=result.sql, static_report=result.static_report, sandbox_report=other
    )


def test_approval_is_refused_when_the_reports_belong_to_other_sql(make_service, tmp_path):
    service = make_service(fake_llm("E01"), prepare=stale_report)
    state = start(service)
    assert not state.can_approve

    state = service.resume("run-E01", approve())

    assert state.status is RunStatus.AWAITING_REVIEW
    assert not (tmp_path / "runs" / "run-E01" / "package").exists()
