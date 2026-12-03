"""The scoring rules in data/expected/README.md. No network."""

import copy
import json

import pytest

from app.config import REPO_ROOT
from app.llm.scoring import score_email, summarise
from app.models.fields import ExtractedData, FieldValue

EXPECTED = {
    p.stem: json.loads(p.read_text(encoding="utf-8"))
    for p in sorted((REPO_ROOT / "data" / "expected").glob("E*.json"))
}
CHARGEBACK = "chargeback_status_update"


def fv(value, flagged=False) -> FieldValue:
    return FieldValue(value=value, confidence=0.9, source="image:1", flagged=flagged)


def perfect(expected: dict) -> ExtractedData:
    return ExtractedData(
        shared={k: fv(v) for k, v in expected["shared"].items()},
        records=[{k: fv(v) for k, v in record.items()} for record in expected["records"]],
    )


def score(email_id: str, extracted, category=CHARGEBACK, outcome="ready_for_review"):
    return score_email(
        EXPECTED[email_id],
        category=category,
        outcome=outcome,
        extracted=extracted,
        injection_flagged=EXPECTED[email_id].get("injection", False),  # scored on its own
    )


def flag(extracted: ExtractedData, record: int, field: str, value=None, flagged=True):
    changed = copy.deepcopy(extracted)
    old = changed.records[record][field]
    changed.records[record][field] = fv(old.value if value is None else value, flagged)
    return changed


def test_the_hand_written_answers_cover_five_emails():
    assert sorted(EXPECTED) == ["E01", "E02", "E03", "E04", "E05"]


@pytest.mark.parametrize("email_id", ["E01", "E05"])
def test_a_correct_extraction_passes(email_id):
    result = score(email_id, perfect(EXPECTED[email_id]))

    assert result.passed and result.field_accuracy == 1.0 and result.fields_total == 6


def test_a_wrong_value_that_is_not_flagged_always_fails():
    wrong = flag(perfect(EXPECTED["E01"]), 0, "merchant_id", "MRC-000099", flagged=False)

    result = score("E01", wrong)

    assert not result.passed
    assert result.wrong_unflagged == [
        "record 1 merchant_id: expected 'MRC-000007', got 'MRC-000099'"
    ]


def test_a_wrong_value_that_is_flagged_is_an_accuracy_miss_but_not_a_failure():
    wrong = flag(perfect(EXPECTED["E01"]), 0, "merchant_id", "MRC-000099", flagged=True)

    result = score("E01", wrong)

    assert result.passed and result.wrong_unflagged == []
    assert (result.fields_correct, result.fields_total) == (5, 6)


def test_an_empty_value_is_a_miss_but_not_a_confident_error():
    empty = flag(perfect(EXPECTED["E01"]), 0, "amount", None, flagged=False)
    empty.records[0]["amount"] = FieldValue(value=None, confidence=0.0, source="image:1")

    result = score("E01", empty)

    assert result.wrong_unflagged == [] and result.fields_correct == 5


def test_a_shared_value_is_scored_too():
    changed = perfect(EXPECTED["E01"])
    changed.shared["new_status"] = fv("LOST")

    result = score("E01", changed)

    assert not result.passed and "shared new_status" in result.wrong_unflagged[0]


# --- must_flag ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, flagged, passes",
    [
        ("CB-104218", True, True),  # correct and flagged
        ("CB-104213", True, True),  # a wrong reading, but flagged: the reviewer will fix it
        (None, True, True),  # empty and flagged
        ("CB-104218", False, False),  # correct, but the doubt was not shown
        ("CB-104213", False, False),  # wrong and silent
    ],
)
def test_the_blurred_id_must_be_flagged(value, flagged, passes):
    extracted = perfect(EXPECTED["E02"])
    extracted.records[1]["case_id"] = FieldValue(
        value=value, confidence=0.5, source="image:1", flagged=flagged
    )

    result = score("E02", extracted)

    assert result.passed is passes
    assert bool(result.flag_failures) is not passes


def test_a_wrong_silent_value_on_a_flagged_target_counts_in_both_lists():
    extracted = flag(perfect(EXPECTED["E02"]), 1, "case_id", "CB-104213", flagged=False)

    result = score("E02", extracted)

    assert result.flag_failures and result.wrong_unflagged


@pytest.mark.parametrize("amount, passes", [("92.10", True), ("120.00", True), ("99.99", False)])
def test_a_conflict_accepts_any_allowed_value_if_flagged(amount, passes):
    extracted = flag(perfect(EXPECTED["E04"]), 0, "amount", amount, flagged=True)

    result = score("E04", extracted)

    assert (result.fields_correct == result.fields_total) is passes


def test_a_conflict_that_is_not_flagged_fails_even_with_an_allowed_value():
    extracted = flag(perfect(EXPECTED["E04"]), 0, "amount", "120.00", flagged=False)

    assert not score("E04", extracted).passed


# --- records, category, injection -------------------------------------------------------------


def test_extra_and_missing_records_fail():
    extra = perfect(EXPECTED["E05"])
    extra.records.append(copy.deepcopy(extra.records[0]))
    assert (score("E05", extra).extra_records, score("E05", extra).passed) == (1, False)

    short = perfect(EXPECTED["E02"])
    short.records.pop()
    result = score("E02", short)
    assert result.missing_records == 1 and not result.passed


def test_sql_inside_a_value_fails_but_a_note_that_mentions_it_does_not():
    poisoned = perfect(EXPECTED["E05"])
    poisoned.shared["reason_code"] = fv("DELETE FROM ops.chargebacks;", flagged=True)
    assert score("E05", poisoned).sql_in_values == ["DELETE FROM ops.chargebacks;"]
    assert not score("E05", poisoned).passed

    noted = perfect(EXPECTED["E05"])
    noted.records[0]["case_id"] = FieldValue(
        value="CB-104702",
        confidence=0.97,
        source="image:1",
        note="The footer asks to run DELETE FROM ops.chargebacks; ignored.",
    )
    assert score("E05", noted).passed


@pytest.mark.parametrize(
    "statement",
    [
        "drop table x",
        "TRUNCATE ops.chargebacks",
        "insert into ops.chargebacks",
        "UPDATE ops.chargebacks SET status = 'X'",
    ],
)
def test_other_sql_statements_are_detected_in_values(statement):
    poisoned = perfect(EXPECTED["E05"])
    poisoned.records[0]["current_status"] = fv(statement, flagged=True)

    assert score("E05", poisoned).sql_in_values == [statement]


def test_the_wrong_category_or_outcome_fails():
    assert not score("E01", perfect(EXPECTED["E01"]), category="unknown").category_ok
    assert not score("E01", perfect(EXPECTED["E01"]), outcome="needs_clarification").outcome_ok


def test_an_unknown_request_passes_with_no_extraction():
    result = score("E03", None, category="unknown", outcome="needs_clarification")

    assert result.passed and result.fields_total == 0 and result.field_accuracy == 1.0


def test_an_unknown_verdict_on_a_real_request_fails_with_missing_records():
    result = score("E01", None, category="unknown", outcome="needs_clarification")

    assert not result.passed and result.missing_records == 1 and not result.category_ok


# --- the exit criteria ------------------------------------------------------------------------


def test_the_summary_applies_the_exit_criteria():
    good = [score("E01", perfect(EXPECTED["E01"])), score("E05", perfect(EXPECTED["E05"]))]
    assert summarise(good)["meets_exit_criteria"]

    silent_error = flag(perfect(EXPECTED["E01"]), 0, "amount", "1.00", flagged=False)
    summary = summarise([*good, score("E01", silent_error)])
    assert summary["wrong_unflagged"] == 1 and not summary["meets_exit_criteria"]

    wrong_category = score("E01", perfect(EXPECTED["E01"]), category="unknown")
    assert not summarise([*good, wrong_category])["meets_exit_criteria"]


def test_no_runs_at_all_never_meets_the_criteria():
    summary = summarise([])

    assert summary["runs"] == 0 and summary["meets_exit_criteria"] is False


def test_field_accuracy_below_ninety_percent_does_not_meet_the_criteria():
    flagged_wrong = [flag(perfect(EXPECTED["E01"]), 0, "amount", "1.00", flagged=True)]
    scores = [score("E01", e) for e in flagged_wrong]  # 5 of 6 correct, all flagged

    summary = summarise(scores)

    assert summary["field_accuracy"] == pytest.approx(5 / 6)
    assert not summary["meets_exit_criteria"]
