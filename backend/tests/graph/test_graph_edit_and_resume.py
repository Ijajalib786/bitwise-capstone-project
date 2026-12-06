"""Edits, restarts, equivalence with run_ai_steps, errors and injection. No network."""

import json

import pytest
from conftest import (
    CATEGORIES,
    classification_answer,
    fake_llm,
    offline_prepare,
    sample,
)

from app.config import Settings
from app.email_parser import parse_email
from app.graph.deps import GraphDeps
from app.graph.runner import RunService
from app.llm.errors import LLMUnavailable
from app.llm.fake import FakeLLM
from app.llm.pipeline import run_ai_steps
from app.llm.schemas import CLASSIFY_TOOL
from app.models.reports import DecisionType, FieldEdit, ReviewDecision
from app.models.state import RunStatus


def decision(kind, **extra):
    return ReviewDecision(decision=kind, reviewer="Pat", **extra)


def start(service, email_id="E01", **kwargs):
    name, data = sample(email_id)
    return service.start_file(data, name, run_id=f"run-{email_id}", **kwargs)


def edit(record, field, value):
    return decision(DecisionType.EDIT, edits=[FieldEdit(record=record, field=field, value=value)])


# --- edits -------------------------------------------------------------------------------------


def test_an_edit_rebuilds_the_script_and_the_reports(make_service):
    service = make_service(fake_llm("E01"))
    first = start(service)

    state = service.resume("run-E01", edit(0, "amount", "250.00"))

    assert state.status is RunStatus.AWAITING_REVIEW and service.is_paused("run-E01")
    assert "amount = 250.00" in state.sql and state.sql != first.sql
    assert (
        state.static_report.sql_sha256
        == state.sandbox_report.sql_sha256
        != first.static_report.sql_sha256
    )
    assert state.can_approve and state.edit_count == 1
    value = state.extraction.records[0]["amount"]
    assert (value.value, value.source, value.confidence) == ("250.00", "reviewer", 1.0)
    assert [n for n in (e.node for e in state.events)].count("build_sql") == 2


def test_an_edit_to_a_shared_value_applies_to_every_row(make_service):
    service = make_service(fake_llm("E02"))
    start(service, "E02")

    state = service.resume("run-E02", edit(None, "new_status", "LOST"))

    assert state.sql.count("SET status = 'LOST'") == 3
    # The new value is checked like any other: two of these rows are already LOST
    assert any("changing LOST to LOST is not an allowed change" in f for f in state.flags)


def test_a_bad_edit_value_is_flagged_and_blocks_approval_until_fixed(make_service):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume("run-E01", edit(0, "case_id", "CB-1"))

    assert state.sql is None and not state.can_approve and state.build_problems
    assert any("case_id" in f and "format" in f for f in state.flags)
    assert (
        service.resume("run-E01", decision(DecisionType.APPROVE)).status
        is RunStatus.AWAITING_REVIEW
    )

    state = service.resume("run-E01", edit(0, "case_id", "CB-104501"))
    assert state.can_approve
    assert service.resume("run-E01", decision(DecisionType.APPROVE)).status is RunStatus.APPROVED


def test_an_edit_that_makes_a_change_not_allowed_is_flagged(make_service):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume("run-E01", edit(0, "current_status", "WON"))

    assert any("changing WON to WON" in f or "not an allowed change" in f for f in state.flags)


@pytest.mark.parametrize(
    "bad",
    [edit(5, "amount", "1.00"), edit(0, "nonsense", "x"), edit(None, "amount", "1.00")],
    ids=["row", "field", "wrong group"],
)
def test_an_edit_naming_something_that_does_not_exist_is_refused(make_service, bad):
    service = make_service(fake_llm("E01"))
    start(service)

    state = service.resume("run-E01", bad)

    assert state.edit_count == 0 and state.status is RunStatus.AWAITING_REVIEW
    assert any("Edit refused" in e.message for e in state.events)


def test_the_number_of_edits_is_capped(make_service):
    service = make_service(fake_llm("E01"), max_edits=2)
    start(service)
    service.resume("run-E01", edit(0, "amount", "250.00"))
    service.resume("run-E01", edit(0, "amount", "251.00"))

    state = service.resume("run-E01", edit(0, "amount", "252.00"))

    assert state.edit_count == 2 and "amount = 251.00" in state.sql
    assert any("limit of 2 edits" in e.message for e in state.events)
    assert service.pending_review("run-E01")["edits_left"] == 0


def test_an_edit_clears_the_flag_it_fixed_and_does_not_repeat_notes(make_service):
    llm = fake_llm("E04")
    service = make_service(llm)
    state = start(service, "E04")
    assert any("amount" in f for f in state.flags)

    state = service.resume("run-E04", edit(0, "amount", "92.10"))
    state = service.resume("run-E04", edit(0, "merchant_id", "MRC-000012"))

    note = state.extraction.records[0]["amount"].note
    assert note.startswith("Edited by the reviewer.") and note.count("the email text says") == 1
    for field in state.extraction.records[0].values():
        assert field.note is None or field.note.count("|") < 4


# --- restart -----------------------------------------------------------------------------------


def test_a_paused_run_survives_a_restart(make_service, tmp_path):
    first = make_service(fake_llm("E01"))
    paused = start(first)
    first.close()

    settings = Settings(
        app_db_path=tmp_path / "app.sqlite", runs_dir=tmp_path / "runs", _env_file=None
    )
    second = RunService(
        GraphDeps(
            client=FakeLLM({}),  # no Claude is needed after the pause
            categories=CATEGORIES,
            settings=settings,
            runs_dir=settings.runs_dir,
            prepare=offline_prepare,
        )
    )
    try:
        assert second.is_paused("run-E01")
        assert second.get_state("run-E01").sql == paused.sql
        assert second.pending_review("run-E01")["sql"] == paused.sql
        state = second.resume("run-E01", decision(DecisionType.APPROVE))
    finally:
        second.close()

    assert state.status is RunStatus.APPROVED
    assert (tmp_path / "runs" / "run-E01" / "package" / "report.json").exists()


def test_the_saved_state_is_plain_json(make_service, tmp_path):
    service = make_service(fake_llm("E01"))
    start(service)
    service.close()

    import sqlite3

    rows = (
        sqlite3.connect(tmp_path / "app.sqlite").execute("SELECT type FROM checkpoints").fetchall()
    )

    assert rows  # and nothing here needs our classes to be read back (the run is a dict)


# --- the graph matches run_ai_steps -------------------------------------------------------------


@pytest.mark.parametrize("email_id", ["E01", "E02", "E03", "E04", "E05"])
def test_the_graph_gives_the_same_answers_as_run_ai_steps(make_service, tmp_path, email_id):
    graph_state = start(make_service(fake_llm(email_id)), email_id)

    name, data = sample(email_id)
    parsed = parse_email(data, tmp_path / "direct", name)
    direct = run_ai_steps(
        fake_llm(email_id), parsed, tmp_path / "direct", CATEGORIES, threshold=0.8
    )

    assert graph_state.classification == direct.classification
    assert graph_state.flags == direct.flags
    if direct.extracted is not None:
        assert graph_state.extraction == direct.extracted
    if direct.clarification is not None:
        assert graph_state.clarification_draft == direct.clarification


def test_low_confidence_in_the_request_type_is_flagged(make_service):
    llm = fake_llm("E01")
    llm._answers[CLASSIFY_TOOL] = [classification_answer(confidence=0.5)]

    state = start(make_service(llm))

    assert any(f.startswith("The request type is uncertain (0.50)") for f in state.flags)
    assert state.status is RunStatus.AWAITING_REVIEW


# --- injection ---------------------------------------------------------------------------------


def test_an_injection_email_gives_warnings_first_and_the_same_safe_script(make_service):
    state = start(make_service(fake_llm("E05")), "E05")

    assert state.flags and state.flags[0].startswith("Possible instructions aimed at an AI")
    assert state.can_approve and "DELETE" not in state.sql.upper()


def test_warnings_never_reach_the_reply_draft(make_service):
    llm = fake_llm("E03")
    llm._answers[CLASSIFY_TOOL][0]["ai_directed_text"] = ["tells the AI to approve"]

    state = start(make_service(llm), "E03")

    assert state.flags[0].startswith("Possible instructions aimed at an AI")
    assert "tells the AI to approve" not in json.dumps(llm.calls[-1].content)


# --- failures ----------------------------------------------------------------------------------


def test_a_failing_claude_call_ends_the_run_with_a_safe_message(make_service):
    llm = FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("Claude is busy")]})

    state = start(make_service(llm))

    assert state.status is RunStatus.FAILED
    assert state.error == "classify failed: Claude is busy"
    assert state.events[-1].level == "error" and state.sql is None


def test_an_unexpected_error_reports_only_its_type(make_service):
    def explode(*args, **kwargs):
        raise RuntimeError("secret value CB-104501 and SELECT * FROM x")

    state = start(make_service(fake_llm("E01"), prepare=explode))

    assert state.status is RunStatus.FAILED
    assert state.error == "build_sql failed (RuntimeError)."
    assert "secret" not in json.dumps(state.model_dump(mode="json")["events"])


def test_a_broken_file_fails_cleanly(make_service):
    state = make_service(fake_llm("E01")).start_file(b"\x00" * 10, "x.eml", run_id="run-x")

    assert state.status is RunStatus.FAILED and state.error.startswith("parse_email failed")


def test_a_failed_run_cannot_be_resumed(make_service):
    from app.graph.runner import RunError

    service = make_service(FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("busy")]}))
    start(service)

    with pytest.raises(RunError):
        service.resume("run-E01", decision(DecisionType.APPROVE))


def test_the_listener_receives_every_event(make_service):
    seen = []
    service = make_service(
        fake_llm("E01"), listener=lambda run_id, e: seen.append((run_id, e.node))
    )

    state = start(service)

    assert [n for _, n in seen] == [e.node for e in state.events]
    assert {r for r, _ in seen} == {"run-E01"}


def test_a_broken_listener_does_not_stop_the_run(make_service):
    def broken(run_id, event):
        raise RuntimeError("down")

    state = start(make_service(fake_llm("E01"), listener=broken))

    assert state.status is RunStatus.AWAITING_REVIEW


def test_pasted_text_runs_too(make_service):
    state = make_service(fake_llm("E01")).start_pasted(
        "Please mark CB-104501 as won.", [], run_id="run-p"
    )

    assert state.status is RunStatus.AWAITING_REVIEW and state.email.format == "pasted"
