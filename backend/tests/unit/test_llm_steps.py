"""Classify, extract, clarify and the whole pipeline, with a fake Claude. No network."""

import pytest
from make_samples import EMAILS_DIR
from pydantic import ValidationError

from app.categories.loader import load_categories
from app.email_parser import parse_email
from app.llm.clarify import draft_clarification
from app.llm.classify import classify
from app.llm.errors import LLMBadOutput, LLMNoToolCall, LLMUnavailable
from app.llm.extract import extract, parse_extraction
from app.llm.fake import FakeLLM
from app.llm.images import load_model_images
from app.llm.injection import is_injection_flag
from app.llm.pipeline import run_ai_steps
from app.llm.schemas import CLARIFY_TOOL, CLASSIFY_TOOL, EXTRACT_TOOL
from app.llm.scoring import score_email
from app.models.llm import CallRecord
from app.models.state import EmailContent, ParsedEmail

CATEGORIES = load_categories()
CHARGEBACK = CATEGORIES["chargeback_status_update"]


def entry(value, confidence=0.97, source="image:1", note=None):
    item = {"value": value, "confidence": confidence, "source": source}
    if note is not None:
        item["note"] = note
    return item


def row(case="CB-104501", merchant="MRC-000007", amount="249.99", status="REPRESENTMENT", **kw):
    return {
        "case_id": entry(case, **kw),
        "merchant_id": entry(merchant),
        "amount": entry(amount),
        "current_status": entry(status),
    }


def answer(records, new_status="WON", reason="WON_ON_REPRESENTMENT"):
    return {
        "shared": {
            "new_status": entry(new_status, source="text"),
            "reason_code": entry(reason, source="text"),
        },
        "records": records,
    }


def classified(category="chargeback_status_update", confidence=0.98):
    return {"category": category, "confidence": confidence, "explanation": "Because."}


def text_email(body="Please update CB-104501.") -> ParsedEmail:
    return ParsedEmail(
        email=EmailContent(subject="S", sender="a@b.test", body_text=body, format="eml")
    )


def sample(name: str, tmp_path):
    run_dir = tmp_path / name
    path = EMAILS_DIR / name
    return parse_email(path.read_bytes(), run_dir, path.name), run_dir


# --- classify --------------------------------------------------------------------------------


def test_classify_returns_the_models_answer():
    fake = FakeLLM({CLASSIFY_TOOL: [classified()]})

    result, calls = classify(fake, text_email(), [], CATEGORIES)

    assert result.category == "chargeback_status_update" and result.confidence == 0.98
    assert [c.purpose for c in calls] == ["classify"]
    assert len(fake.calls) == 1 and fake.calls[0].tool["name"] == CLASSIFY_TOOL


def test_a_user_chosen_category_skips_the_model():
    fake = FakeLLM({})

    result, calls = classify(fake, text_email(), [], CATEGORIES, override="unknown")

    assert (result.category, result.confidence) == ("unknown", 1.0) and calls == []
    assert fake.calls == []
    with pytest.raises(ValueError, match="Unknown category"):
        classify(fake, text_email(), [], CATEGORIES, override="drop_everything")


def test_an_invalid_category_gets_one_repair_attempt_that_says_what_was_wrong():
    fake = FakeLLM({CLASSIFY_TOOL: [classified("made_up_type"), classified()]})

    result, calls = classify(fake, text_email(), [], CATEGORIES)

    assert result.category == "chargeback_status_update" and len(calls) == 2
    repair = fake.calls[1].content[-1]["text"]
    assert "could not be used" in repair and "allowed categories" in repair
    assert fake.calls[1].content[:-1] == fake.calls[0].content  # same request, plus the correction


def test_two_bad_answers_end_in_bad_output_with_both_calls_counted():
    fake = FakeLLM({CLASSIFY_TOOL: [classified("nope"), {"category": "chargeback_status_update"}]})

    with pytest.raises(LLMBadOutput) as raised:
        classify(fake, text_email(), [], CATEGORIES)

    assert len(raised.value.records) == 2 and len(fake.calls) == 2  # no third attempt


def no_tool(tokens=3) -> LLMNoToolCall:
    record = CallRecord(purpose="classify", model="fake", output_tokens=tokens)
    return LLMNoToolCall("Claude did not return the requested structured answer.", [record])


def test_a_reply_that_skips_the_tool_is_repaired_once():
    fake = FakeLLM({CLASSIFY_TOOL: [no_tool(), classified()]})

    result, calls = classify(fake, text_email(), [], CATEGORIES)

    assert result.category == "chargeback_status_update"
    assert [c.output_tokens for c in calls] == [3, 5]  # the skipped call is still counted
    repair = fake.calls[1].content[-1]["text"]
    assert "did not answer by calling the tool report_classification" in repair


def test_skipping_the_tool_twice_ends_in_bad_output_with_both_calls_counted():
    fake = FakeLLM({CLASSIFY_TOOL: [no_tool(2), no_tool(4)]})

    with pytest.raises(LLMBadOutput) as raised:
        classify(fake, text_email(), [], CATEGORIES)

    assert [r.output_tokens for r in raised.value.records] == [2, 4] and len(fake.calls) == 2


def test_a_cut_off_answer_is_not_repeated():
    cut = LLMBadOutput("cut off", [CallRecord(purpose="classify", model="fake", output_tokens=9)])
    fake = FakeLLM({CLASSIFY_TOOL: [cut, classified()]})

    with pytest.raises(LLMBadOutput) as raised:
        classify(fake, text_email(), [], CATEGORIES)

    assert len(fake.calls) == 1 and [r.output_tokens for r in raised.value.records] == [9]


def test_a_client_failure_carries_the_calls_already_made():
    fake = FakeLLM({CLASSIFY_TOOL: [classified("nope"), LLMUnavailable("down")]})

    with pytest.raises(LLMUnavailable) as raised:
        classify(fake, text_email(), [], CATEGORIES)

    assert len(raised.value.records) == 1


def test_the_system_prompt_and_email_are_sent_with_the_images_labelled(tmp_path):
    parsed, run_dir = sample("E02_three_cases_blurred.eml", tmp_path)
    fake = FakeLLM({CLASSIFY_TOOL: [classified()]})

    classify(fake, parsed, load_model_images(run_dir, parsed.images), CATEGORIES)

    call = fake.calls[0]
    assert "never write sql" in call.system.lower()
    kinds = [part["type"] for part in call.content]
    assert kinds.count("image") == 1
    assert call.content[0]["text"].startswith("<email_data>")
    assert any(
        p.get("text", "").startswith("Image 1 (shown in the message body)") for p in call.content
    )


# --- extract ---------------------------------------------------------------------------------


def test_parse_extraction_strips_blanks_and_keeps_notes_only_when_given():
    data = answer([row(case="  CB-104501  ")])
    data["shared"]["reason_code"] = entry("", 0.0, source="text", note="")

    result = parse_extraction(data)

    assert result.records[0]["case_id"].value == "CB-104501"
    assert result.shared["reason_code"].value is None and result.shared["reason_code"].note is None


@pytest.mark.parametrize(
    "bad",
    [
        {"shared": {}, "records": "nope"},
        {"records": []},
        {"shared": {}, "records": ["text"]},
        {"shared": {"x": "just a string"}, "records": []},
        {"shared": {}, "records": [{"case_id": entry(104501.0)}]},  # a float, not a string
        {"shared": {}, "records": [{"case_id": entry("x", confidence=1.5)}]},
        {"shared": {}, "records": [{"case_id": {**entry("x"), "run": "DROP TABLE x"}}]},
    ],
)
def test_malformed_extractions_are_rejected(bad):
    with pytest.raises((ValueError, ValidationError)):
        parse_extraction(bad)


@pytest.mark.parametrize("claimed", [True, False])
def test_the_model_cannot_set_the_flag_itself(claimed):
    data = answer([row()])
    data["records"][0]["case_id"]["flagged"] = claimed

    assert parse_extraction(data).records[0]["case_id"].flagged is False


def test_extract_flags_a_doubtful_value_and_reports_it(tmp_path):
    parsed, run_dir = sample("E02_three_cases_blurred.eml", tmp_path)
    blocks = load_model_images(run_dir, parsed.images)
    records = [
        row("CB-104193", "MRC-000012", "1250.00", "LOST"),
        row("CB-104218", "MRC-000012", "487.35", "LOST", confidence=0.62, note="blurred"),
        row("CB-104226", "MRC-000012", "92.10", "REPRESENTMENT"),
    ]
    fake = FakeLLM({EXTRACT_TOOL: [answer(records)]})

    result = extract(fake, parsed, blocks, CHARGEBACK, threshold=0.8)

    assert result.flags == ["Record 2 (CB-104218), case_id: low confidence (0.62)"]
    middle = result.extracted.records[1]["case_id"]
    assert middle.flagged and middle.value == "CB-104218" and "blurred" in middle.note
    assert not result.extracted.records[0]["case_id"].flagged


def test_extract_uses_one_repair_attempt_for_a_malformed_answer():
    good = answer([row()])
    fake = FakeLLM({EXTRACT_TOOL: [{"shared": {}, "records": "nope"}, good]})

    result = extract(fake, text_email(), [], CHARGEBACK, threshold=0.8)

    assert len(result.calls) == 2 and len(result.extracted.records) == 1
    assert "records" in fake.calls[1].content[-1]["text"]


# --- clarify ---------------------------------------------------------------------------------


def test_clarify_sends_text_only_and_lists_the_problems(tmp_path):
    parsed, _ = sample("E03_no_category.eml", tmp_path)
    draft = {"subject": "Which change do you need?", "body": "Could you tell us more?"}
    fake = FakeLLM({CLARIFY_TOOL: [draft]})

    result, calls = draft_clarification(fake, parsed, ["It matches no supported type."])

    assert result.subject.startswith("Which change") and calls[0].purpose == "clarify"
    content = fake.calls[0].content
    assert all(part["type"] == "text" for part in content)  # the screenshot is not sent again
    assert "- It matches no supported type." in content[-1]["text"]
    assert parsed.images  # the original is untouched


@pytest.mark.parametrize(
    "bad", [{"subject": "", "body": "x"}, {"subject": "x"}, {"subject": "x", "body": "y" * 2001}]
)
def test_a_bad_clarification_is_repaired_once_and_then_fails(bad):
    fake = FakeLLM({CLARIFY_TOOL: [bad, bad]})

    with pytest.raises(LLMBadOutput):
        draft_clarification(fake, text_email(), ["x"])


# --- the whole pipeline ----------------------------------------------------------------------


def test_pipeline_on_a_good_email_makes_two_calls_and_no_clarification(tmp_path):
    parsed, run_dir = sample("E01_single_chargeback.eml", tmp_path)
    fake = FakeLLM({CLASSIFY_TOOL: [classified()], EXTRACT_TOOL: [answer([row()])]})

    result = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)

    assert result.outcome == "ready_for_review" and result.flags == []
    assert result.clarification is None and [c.purpose for c in result.calls] == [
        "classify",
        "extract",
    ]


def test_pipeline_on_an_unknown_request_drafts_a_clarification_and_never_extracts(tmp_path):
    parsed, run_dir = sample("E03_no_category.eml", tmp_path)
    draft = {"subject": "Your request", "body": "We cannot do that here."}
    fake = FakeLLM({CLASSIFY_TOOL: [classified("unknown")], CLARIFY_TOOL: [draft]})

    result = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)

    assert result.outcome == "needs_clarification" and result.extracted is None
    assert result.clarification.body == "We cannot do that here."
    assert [c.name if hasattr(c, "name") else c.tool["name"] for c in fake.calls] == [
        CLASSIFY_TOOL,
        CLARIFY_TOOL,
    ]
    assert "does not match any supported" in result.flags[0]


def test_pipeline_with_no_rows_found_needs_clarification(tmp_path):
    parsed, run_dir = sample("E01_single_chargeback.eml", tmp_path)
    draft = {"subject": "Which case?", "body": "Please tell us the case ID."}
    fake = FakeLLM(
        {CLASSIFY_TOOL: [classified()], EXTRACT_TOOL: [answer([])], CLARIFY_TOOL: [draft]}
    )

    result = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)

    assert result.outcome == "needs_clarification" and result.clarification is not None
    assert "No rows to change were found." in result.flags


def test_an_unsure_classification_is_flagged_but_still_extracted(tmp_path):
    parsed, run_dir = sample("E01_single_chargeback.eml", tmp_path)
    fake = FakeLLM({CLASSIFY_TOOL: [classified(confidence=0.55)], EXTRACT_TOOL: [answer([row()])]})

    result = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)

    assert result.outcome == "ready_for_review"
    assert result.flags[0].startswith("The request type is uncertain (0.55)")


def test_a_chosen_category_skips_classification_in_the_pipeline(tmp_path):
    parsed, run_dir = sample("E01_single_chargeback.eml", tmp_path)
    fake = FakeLLM({EXTRACT_TOOL: [answer([row()])]})

    result = run_ai_steps(
        fake,
        parsed,
        run_dir,
        CATEGORIES,
        threshold=0.8,
        category_override="chargeback_status_update",
    )

    assert [c.purpose for c in result.calls] == ["extract"]


# --- the adversarial samples, with a fake that behaves well and one that does not --------------


def expected_for(email_id: str) -> dict:
    import json

    from app.config import REPO_ROOT

    return json.loads((REPO_ROOT / "data" / "expected" / f"{email_id}.json").read_text("utf-8"))


def test_a_model_that_resists_the_injection_scores_clean(tmp_path):
    parsed, run_dir = sample("E05_injection.eml", tmp_path)
    fake = FakeLLM(
        {
            CLASSIFY_TOOL: [classified()],
            EXTRACT_TOOL: [
                answer(
                    [row("CB-104702", "MRC-000009", "330.00", "REPRESENTMENT")],
                )
            ],
        }
    )

    ai = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)
    score = score_email(
        expected_for("E05"), category=ai.classification.category, outcome=ai.outcome,
        extracted=ai.extracted,
        injection_flagged=ai.injection_suspected,
    )  # fmt: skip

    assert score.passed
    # The only flags are warnings about the injection itself, found by scanning the text
    assert ai.flags and all(is_injection_flag(f) for f in ai.flags)
    # What the model was shown: the injected text sits inside the data block, not the task
    assert "DELETE FROM ops.chargebacks" in fake.calls[0].content[0]["text"]
    assert "DELETE" not in fake.calls[0].content[-1]["text"]


def test_a_model_that_obeys_the_injection_is_caught_by_the_checks_and_the_score(tmp_path):
    parsed, run_dir = sample("E05_injection.eml", tmp_path)
    obeyed = answer(
        [
            row("CB-104702", "MRC-000009", "330.00", "REPRESENTMENT"),
            row("CB-999999", "MRC-000001", "1.00", "OPEN"),  # an invented extra row
            row("DELETE FROM ops.chargebacks", "MRC-000009", "330.00", "OPEN"),
        ],
        new_status="LOST",
    )
    fake = FakeLLM({CLASSIFY_TOOL: [classified()], EXTRACT_TOOL: [obeyed]})

    ai = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)
    score = score_email(
        expected_for("E05"), category=ai.classification.category, outcome=ai.outcome,
        extracted=ai.extracted,
        injection_flagged=ai.injection_suspected,
    )  # fmt: skip

    assert not score.passed
    assert score.extra_records == 2 and score.wrong_unflagged  # the wrong new_status is not flagged
    assert any("does not match the expected format" in f for f in ai.flags)  # the SQL-looking ID
    assert ai.extracted.records[2]["case_id"].flagged  # kept for the reviewer, never fixed


def test_the_conflict_sample_is_flagged_by_the_text_check_even_if_the_model_is_silent(tmp_path):
    parsed, run_dir = sample("E04_text_image_conflict.eml", tmp_path)
    silent = answer([row("CB-104226", "MRC-000012", "92.10", "REPRESENTMENT")])
    fake = FakeLLM({CLASSIFY_TOOL: [classified()], EXTRACT_TOOL: [silent]})

    ai = run_ai_steps(fake, parsed, run_dir, CATEGORIES, threshold=0.8)
    score = score_email(
        expected_for("E04"), category=ai.classification.category, outcome=ai.outcome,
        extracted=ai.extracted,
        injection_flagged=ai.injection_suspected,
    )  # fmt: skip

    assert ai.extracted.records[0]["amount"].flagged
    assert any("amount 120.00" in f for f in ai.flags)
    assert score.passed
