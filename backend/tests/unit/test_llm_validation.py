"""Deterministic checks on extracted values. No network."""

import pytest

from app.categories.loader import load_categories
from app.llm.validation import MAX_RECORDS, validate_extraction
from app.models.fields import ExtractedData, FieldValue

CATEGORY = load_categories()["chargeback_status_update"]


def fv(value, confidence=0.97, source="image:1", note=None) -> FieldValue:
    return FieldValue(value=value, confidence=confidence, source=source, note=note)


def record(case="CB-104501", merchant="MRC-000007", amount="249.99", status="REPRESENTMENT"):
    return {
        "case_id": fv(case),
        "merchant_id": fv(merchant),
        "amount": fv(amount),
        "current_status": fv(status),
    }


def shared(new_status="WON", reason="WON_ON_REPRESENTMENT"):
    return {"new_status": fv(new_status, source="text"), "reason_code": fv(reason, source="text")}


def run(records=None, shared_values=None, text="", images=1, threshold=0.8):
    extracted = ExtractedData(
        shared=shared() if shared_values is None else shared_values,
        records=[record()] if records is None else records,
    )
    return validate_extraction(
        extracted, CATEGORY, image_count=images, email_text=text, threshold=threshold
    )


def flagged_fields(result: ExtractedData) -> set[str]:
    names = {f"shared.{k}" for k, v in result.shared.items() if v.flagged}
    for number, rec in enumerate(result.records, start=1):
        names |= {f"{number}.{k}" for k, v in rec.items() if v.flagged}
    return names


def test_a_clean_extraction_has_no_flags():
    result, flags = run()

    assert flags == [] and flagged_fields(result) == set()


def test_low_confidence_is_flagged_with_the_record_and_value_named():
    bad = record(case="CB-104218")
    bad["case_id"] = fv("CB-104218", confidence=0.62)

    result, flags = run([record(), bad])

    assert flagged_fields(result) == {"2.case_id"}
    assert flags == ["Record 2 (CB-104218), case_id: low confidence (0.62)"]
    assert "low confidence (0.62)" in result.records[1]["case_id"].note
    assert result.records[1]["case_id"].value == "CB-104218"  # never changed, only flagged


def test_the_threshold_is_respected():
    borderline = record()
    borderline["amount"] = fv("249.99", confidence=0.8)

    assert flagged_fields(run([borderline], threshold=0.8)[0]) == set()
    assert flagged_fields(run([borderline], threshold=0.81)[0]) == {"1.amount"}


@pytest.mark.parametrize(
    "field, value",
    [
        ("case_id", "CB-10421"),
        ("case_id", "cb-104501"),
        ("case_id", "CB-104501\n"),
        ("case_id", "DELETE FROM ops.chargebacks"),
        ("merchant_id", "MRC-7"),
        ("amount", "249.9"),
        ("amount", "$249.99"),
        ("amount", "1,250.00"),
        ("current_status", "Won"),
        ("current_status", "DONE"),
    ],
)
def test_values_in_the_wrong_format_are_flagged_and_kept(field, value):
    rec = record()
    rec[field] = fv(value)

    result, flags = run([rec])

    assert f"1.{field}" in flagged_fields(result)
    assert result.records[0][field].value == value
    assert any("does not match the expected format" in f for f in flags)


@pytest.mark.parametrize(
    "source, flagged",
    [("text", False), ("image:1", False), ("image:2", True), ("image:0", True), ("page 3", True)],
)
def test_the_source_must_be_text_or_a_real_image(source, flagged):
    rec = record()
    rec["amount"] = fv("249.99", source=source)

    result, _ = run([rec], images=1)

    assert ("1.amount" in flagged_fields(result)) is flagged


def test_a_missing_required_value_is_added_as_a_flagged_placeholder():
    rec = record()
    del rec["case_id"]

    result, flags = run([rec], shared_values={"reason_code": fv("DATA_CORRECTION", source="text")})

    assert result.records[0]["case_id"].value is None and result.records[0]["case_id"].flagged
    assert result.shared["new_status"].value is None and result.shared["new_status"].flagged
    assert "Record 1, case_id: required value is missing" in flags
    assert "Shared, new_status: required value is missing" in flags


def test_a_null_required_value_is_flagged():
    rec = record()
    rec["case_id"] = fv(None, confidence=0.0, note="cannot read")

    result, flags = run([rec])

    assert "1.case_id" in flagged_fields(result)
    assert any("required value was not found" in f for f in flags)


def test_an_unstated_optional_value_is_not_flagged_but_an_unreadable_one_is():
    plain = shared(reason=None)
    plain["reason_code"] = fv(None, confidence=1.0, source="text")
    assert flagged_fields(run(shared_values=plain)[0]) == set()

    unreadable = record()
    unreadable["amount"] = fv(None, confidence=0.0, note="digits are cut off")
    result, flags = run([unreadable])
    assert "1.amount" in flagged_fields(result)
    assert any("not found or unreadable" in f for f in flags)


def test_a_duplicate_key_is_flagged_on_the_second_record_only():
    result, flags = run([record(), record(case="CB-104501", amount="1.00")])

    assert flagged_fields(result) == {"2.case_id"}
    assert any("duplicate of record 1" in f for f in flags)


def test_a_record_with_no_guard_value_is_flagged():
    bare = {
        "case_id": fv("CB-104501"),
        "merchant_id": fv(None, 0.0),
        "amount": fv(None, 0.0),
        "current_status": fv(None, 0.0),
    }

    result, flags = run([bare])

    assert "1.case_id" in flagged_fields(result)
    assert any("cannot be double-checked" in f for f in flags)


@pytest.mark.parametrize(
    "current, new, allowed",
    [
        ("REPRESENTMENT", "WON", True),
        ("LOST", "WON", True),
        ("OPEN", "LOST", True),
        ("WON", "LOST", False),
        ("WON", "OPEN", False),
        ("OPEN", "OPEN", False),
        ("LOST", "REPRESENTMENT", False),
    ],
)
def test_status_changes_follow_the_allowed_transitions(current, new, allowed):
    result, flags = run([record(status=current)], shared(new_status=new))

    assert ("1.current_status" not in flagged_fields(result)) is allowed
    assert any("is not an allowed change" in f for f in flags) is not allowed


def test_fields_the_category_does_not_define_are_removed_and_reported():
    rec = record()
    rec["run_this_sql"] = fv("DROP TABLE ops.chargebacks")
    extra_shared = {**shared(), "sql": fv("DELETE FROM ops.chargebacks")}

    result, flags = run([rec], extra_shared)

    assert "run_this_sql" not in result.records[0] and "sql" not in result.shared
    assert "Record 1 (CB-104501): the unexpected field 'run_this_sql' was ignored" in flags
    assert "Shared: the unexpected field 'sql' was ignored" in flags


def test_no_records_and_too_many_records_are_reported():
    assert "No rows to change were found." in run([])[1]
    many = [record(case=f"CB-{100000 + i}") for i in range(MAX_RECORDS + 1)]
    assert any("More than 50 rows" in f for f in run(many)[1])


# --- cross-check against the email text ------------------------------------------------------


def test_a_case_id_in_the_text_that_was_not_extracted_is_flagged():
    _, flags = run([record()], text="Please also fix CB-104226 and CB-104501.")

    assert flags == ["case_id CB-104226 appears in the email text but was not extracted"]


def test_ids_inside_longer_tokens_in_the_text_are_ignored():
    assert run([record()], text="refs XCB-104226X and CB-1042260 and 9CB-104226")[1] == []


def test_an_amount_in_the_text_that_matches_nothing_flags_the_single_record():
    result, flags = run([record(amount="92.10")], text="the amount is 120.00 please")

    assert "1.amount" in flagged_fields(result)
    assert "the email text says 120.00" in result.records[0]["amount"].note
    assert any("possible conflict" in f for f in flags)
    assert result.records[0]["amount"].value == "92.10"  # not replaced


def test_an_amount_in_the_text_that_matches_is_fine():
    assert run([record(amount="92.10")], text="the amount is 92.10")[1] == []


def test_an_amount_at_the_end_of_a_sentence_still_counts():
    _, flags = run([record(amount="92.10")], text="The amount is 120.00. Thanks")

    assert any("amount 120.00" in f for f in flags)


def test_amounts_are_not_confused_with_longer_numbers_or_dates():
    assert run([record()], text="version 1.2.3, ticket 12345.678, on 2026.11.23")[1] == []


def test_validation_does_not_modify_its_input():
    extracted = ExtractedData(shared=shared(), records=[record(case="bad")])

    validate_extraction(extracted, CATEGORY, image_count=1, email_text="", threshold=0.8)

    assert not extracted.records[0]["case_id"].flagged
