import pytest
from pydantic import ValidationError

from app.models.fields import Classification, ExtractedData, FieldValue
from app.models.reports import (
    CheckResult,
    ExecutionReport,
    ReviewDecision,
    SandboxReport,
    StaticReport,
    sql_digest,
)
from app.models.state import RequestState

SQL = "SELECT 1;"


def static_report(passed: bool = True, sql: str = SQL) -> StaticReport:
    return StaticReport(
        sql_sha256=sql_digest(sql), checks=[CheckResult(rule="approved_tables", passed=passed)]
    )


def sandbox_report(expected: int = 3, actual: int = 3, sql: str = SQL, **extra) -> SandboxReport:
    return SandboxReport(
        sql_sha256=sql_digest(sql), expected_rows=expected, actual_rows=actual, **extra
    )


def state(**overrides) -> RequestState:
    values = {
        "run_id": "run-1",
        "sql": SQL,
        "static_report": static_report(),
        "sandbox_report": sandbox_report(),
    }
    return RequestState(**(values | overrides))


def edit(record=0, field="new_status", value="WON") -> dict:
    return {"record": record, "field": field, "value": value}


def three_records() -> ExtractedData:
    def case(case_id: str, confidence: float) -> dict:
        flagged = confidence < 0.8
        return {
            "case_id": FieldValue(
                value=case_id, confidence=confidence, source="image:1", flagged=flagged
            )
        }

    return ExtractedData(
        shared={"new_status": FieldValue(value="WON", confidence=0.98, source="text:L2")},
        records=[case("CB-100001", 0.97), case("CB-100002", 0.62), case("CB-100003", 0.95)],
    )


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_confidence_out_of_range_rejected(confidence):
    with pytest.raises(ValidationError):
        FieldValue(value="x", confidence=confidence, source="image:1")
    with pytest.raises(ValidationError):
        Classification(category="unknown", confidence=confidence, explanation="")


@pytest.mark.parametrize("value", [12.5, True, {"sql": "x"}, ["CB-100001", "CB-100002"]])
def test_field_value_rejects_unsupported_types(value):
    with pytest.raises(ValidationError):
        FieldValue(value=value, confidence=0.9, source="image:1")


def test_field_value_requires_a_source():
    with pytest.raises(ValidationError):
        FieldValue(value="x", confidence=0.9, source="  ")


@pytest.mark.parametrize(
    "payload",
    [
        {"decision": "approve", "reviewer": " "},
        {"decision": "reject", "reviewer": "r"},
        {"decision": "reject", "reviewer": "r", "reason": "  "},
        {"decision": "clarify", "reviewer": "r"},
        {"decision": "edit", "reviewer": "r"},
        {"decision": "approve", "reviewer": "r", "edits": [edit()]},
        {"decision": "edit", "reviewer": "r", "edits": [edit(), edit(value="LOST")]},
        {"decision": "edit", "reviewer": "r", "edits": [edit(record=-1)]},
        {"decision": "edit", "reviewer": "r", "edits": [edit(record="0")]},
        {"decision": "edit", "reviewer": "r", "edits": [edit(value=1.5)]},
        # record must be stated, so a shared edit is never made by accident
        {"decision": "edit", "reviewer": "r", "edits": [{"field": "case_id", "value": "x"}]},
    ],
)
def test_incomplete_or_inconsistent_decisions_rejected(payload):
    with pytest.raises(ValidationError):
        ReviewDecision(**payload)


def test_same_field_can_be_edited_on_different_records():
    decision = ReviewDecision(
        decision="edit",
        reviewer="r",
        edits=[edit(record=0), edit(record=1), edit(record=None)],
    )

    assert len(decision.edits) == 3


def test_each_record_keeps_its_own_confidence():
    extraction = three_records()

    assert [record["case_id"].flagged for record in extraction.records] == [False, True, False]
    assert extraction.records[1]["case_id"].confidence == 0.62


def test_empty_record_rejected():
    with pytest.raises(ValidationError):
        ExtractedData(records=[{}])


def test_can_approve_when_both_reports_pass():
    assert state().can_approve


@pytest.mark.parametrize(
    "overrides",
    [
        {"sql": None},
        {"static_report": None},
        {"sandbox_report": None},
        {"static_report": StaticReport(sql_sha256=sql_digest(SQL), checks=[])},
        {"static_report": static_report(passed=False)},
        {"sandbox_report": sandbox_report(expected=3, actual=2)},
        {"sandbox_report": sandbox_report(expected=0, actual=0)},
        {"sandbox_report": sandbox_report(error="syntax error")},
        # SQL changed after it was checked
        {"sql": "SELECT 2;"},
        {"static_report": static_report(sql="SELECT 2;")},
        {"sandbox_report": sandbox_report(sql="SELECT 2;")},
    ],
)
def test_cannot_approve(overrides):
    assert not state(**overrides).can_approve


def test_forged_passed_flag_is_ignored():
    payload = sandbox_report(expected=3, actual=2).model_dump() | {"passed": True}

    assert not SandboxReport.model_validate(payload).passed


def test_state_survives_json_round_trip():
    original = state(extraction=three_records())

    restored = RequestState.model_validate_json(original.model_dump_json())

    assert restored == original
    assert restored.can_approve


def execution_report(**overrides) -> ExecutionReport:
    values = {
        "run_id": "run-1",
        "email_ref": "sample.eml",
        "classification": Classification(category="c", confidence=1, explanation=""),
        "extraction": three_records(),
        "sql": SQL,
        "static_report": static_report(),
        "sandbox_report": sandbox_report(),
        "review": ReviewDecision(decision="approve", reviewer="r"),
    }
    return ExecutionReport(**(values | overrides))


def test_execution_report_built_for_approved_checked_script():
    assert execution_report().review.reviewer == "r"


@pytest.mark.parametrize(
    "overrides",
    [
        {"review": ReviewDecision(decision="reject", reviewer="r", reason="wrong case")},
        {"static_report": static_report(passed=False)},
        {"sandbox_report": sandbox_report(actual=1)},
        {"sql": "SELECT 2;"},
    ],
)
def test_execution_report_refused_without_approval_and_passing_checks(overrides):
    with pytest.raises(ValidationError):
        execution_report(**overrides)
