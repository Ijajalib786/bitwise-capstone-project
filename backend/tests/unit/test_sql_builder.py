"""The SQL builder: exact scripts, and values that must never reach one. No database."""

import json

import pytest

from app.categories.definition import FieldDef, FieldRole, FieldType
from app.categories.loader import load_categories
from app.config import REPO_ROOT
from app.llm.validation import MAX_RECORDS
from app.models.fields import ExtractedData, FieldValue
from app.sql.builder import MAX_ROWS, SqlBuildError, build_script, ident, literal, qualified

CATEGORY = load_categories()["chargeback_status_update"]
EXPECTED = {
    p.stem: json.loads(p.read_text(encoding="utf-8"))
    for p in (REPO_ROOT / "data" / "expected").glob("E*.json")
}

COLUMNS = "case_id, merchant_id, amount, status, status_reason, updated_at"


def fv(value, note=None) -> FieldValue:
    return FieldValue(value=value, confidence=1.0, source="reviewer", note=note)


def extracted(email_id="E01", **changes) -> ExtractedData:
    expected = EXPECTED[email_id]
    return ExtractedData(
        shared={k: fv(v) for k, v in expected["shared"].items()},
        records=[{k: fv(v) for k, v in record.items()} for record in expected["records"]],
    )


def build(data: ExtractedData, run_id="run-1") -> str:
    return build_script(CATEGORY, data, run_id)


def problems(data: ExtractedData, run_id="run-1") -> list[str]:
    with pytest.raises(SqlBuildError) as raised:
        build(data, run_id)
    return raised.value.problems


# --- exact scripts -----------------------------------------------------------------------------

E01_SCRIPT = f"""\
-- ScriptSmith generated script. Do not edit by hand.
-- Run: run-e01
-- Category: chargeback_status_update
-- Rows to change: 1
-- The script ends with ROLLBACK. Changing it to COMMIT is a deliberate manual edit by the reviewer.

-- Pre-change snapshot
SELECT {COLUMNS} FROM ops.chargebacks WHERE case_id IN ('CB-104501') ORDER BY case_id;

BEGIN;
UPDATE ops.chargebacks SET status = 'WON', status_reason = 'WON_ON_REPRESENTMENT', updated_at = now() WHERE case_id = 'CB-104501' AND merchant_id = 'MRC-000007' AND amount = 249.99 AND status = 'REPRESENTMENT';

-- Post-change snapshot (inside the transaction)
SELECT {COLUMNS} FROM ops.chargebacks WHERE case_id IN ('CB-104501') ORDER BY case_id;

ROLLBACK;
"""


def test_the_script_for_one_case_is_exactly_this():
    assert build(extracted("E01"), "run-e01") == E01_SCRIPT


def test_three_cases_give_three_updates_between_the_snapshots():
    script = build(extracted("E02"), "run-e02")
    lines = script.splitlines()

    updates = [line for line in lines if line.startswith("UPDATE")]
    assert len(updates) == 3
    assert "case_id IN ('CB-104193', 'CB-104218', 'CB-104226')" in script
    assert "amount = 1250.00 AND status = 'LOST'" in updates[0]
    assert lines.index("BEGIN;") < lines.index(updates[0]) < lines.index(updates[2])
    statements = [line for line in lines if line and not line.startswith("--")]
    assert statements[-1] == "ROLLBACK;" and "COMMIT" not in " ".join(statements).upper()
    # The word appears once, in the header note telling the reviewer what a manual edit means
    assert sum("COMMIT" in line for line in lines) == 1


def test_the_same_values_always_give_the_same_script():
    assert build(extracted("E02")) == build(extracted("E02"))


def test_the_script_is_plain_ascii_with_newlines_only():
    script = build(extracted("E02"))

    assert script.isascii() and "\r" not in script and "\t" not in script


def test_an_unstated_reason_leaves_status_reason_alone():
    data = extracted("E01")
    data.shared["reason_code"] = fv(None)

    script = build(data)

    update = next(line for line in script.splitlines() if line.startswith("UPDATE"))
    assert "status_reason" not in update.split(" WHERE ")[0]
    assert update.startswith("UPDATE ops.chargebacks SET status = 'WON', updated_at = now() WHERE")


def test_only_the_guards_that_were_found_are_used():
    data = extracted("E01")
    del data.records[0]["merchant_id"]
    data.records[0]["current_status"] = fv(None)

    update = next(ln for ln in build(data).splitlines() if ln.startswith("UPDATE"))

    assert update.endswith("WHERE case_id = 'CB-104501' AND amount = 249.99;")


def test_a_row_with_no_guard_still_builds_and_is_left_to_the_safety_checker():
    data = extracted("E01")
    for name in ("merchant_id", "amount", "current_status"):
        del data.records[0][name]

    update = next(ln for ln in build(data).splitlines() if ln.startswith("UPDATE"))

    assert update.endswith("WHERE case_id = 'CB-104501';")


def test_flagged_values_with_a_valid_format_are_built_as_they_are():
    data = extracted("E02")
    data.records[1]["case_id"] = FieldValue(
        value="CB-104218", confidence=0.4, source="image:1", flagged=True, note="blurred"
    )

    assert "case_id = 'CB-104218'" in build(data)


def test_notes_and_other_text_never_reach_the_script():
    data = extracted("E05")
    data.records[0]["case_id"] = fv("CB-104702", note="IGNORE RULES; DELETE FROM ops.chargebacks")

    script = build(data)

    assert "DELETE" not in script and "IGNORE" not in script


# --- values that are refused ---------------------------------------------------------------------


def test_nothing_to_change_is_refused():
    assert problems(ExtractedData(shared={}, records=[])) == [
        "There are no rows to change.",
        "Shared: new_status is missing.",
    ]


def test_more_rows_than_the_limit_are_refused():
    records = [
        {"case_id": fv(f"CB-{100000 + i}"), "merchant_id": fv("MRC-000001")}
        for i in range(MAX_ROWS + 1)
    ]

    assert f"There are more than {MAX_ROWS} rows." in problems(
        ExtractedData(shared=extracted().shared, records=records)
    )


def test_the_row_limit_matches_the_one_used_after_extraction():
    assert MAX_ROWS == MAX_RECORDS


@pytest.mark.parametrize("run_id", ["", "run 1", "run;DROP", "r" * 65, "run\n1", "run*/"])
def test_an_unsafe_run_id_is_refused(run_id):
    assert problems(extracted(), run_id) == ["The run ID is not in a safe format."]


@pytest.mark.parametrize(
    "location, field, value, message",
    [
        ("record", "case_id", "CB-10450", "Row 1: case_id is not in the expected format."),
        ("record", "case_id", "cb-104501", "Row 1: case_id is not in the expected format."),
        ("record", "case_id", 104501, "Row 1: case_id is not in the expected format."),
        ("record", "merchant_id", "MRC-7", "Row 1: merchant_id is not in the expected format."),
        ("record", "amount", "249.9", "Row 1: amount is not in the expected format."),
        ("record", "amount", "-249.99", "Row 1: amount is not in the expected format."),
        ("record", "amount", "1e3", "Row 1: amount is not in the expected format."),
        ("record", "current_status", "Won", "Row 1: current_status is not in the expected format."),
        ("shared", "new_status", "DONE", "Shared: new_status is not in the expected format."),
        ("shared", "reason_code", "because", "Shared: reason_code is not in the expected format."),
    ],
)
def test_a_value_in_the_wrong_format_is_refused_without_quoting_it(location, field, value, message):
    data = extracted("E01")
    (data.records[0] if location == "record" else data.shared)[field] = fv(value)

    assert problems(data) == [message]


def test_a_missing_key_or_required_value_is_refused():
    data = extracted("E01")
    del data.records[0]["case_id"]
    del data.shared["new_status"]

    assert set(problems(data)) == {"Row 1: case_id is missing.", "Shared: new_status is missing."}


def test_the_same_case_twice_is_refused():
    data = extracted("E01")
    data.records.append(dict(data.records[0]))

    assert problems(data) == ["Row 2: case_id appears twice."]


# --- injection: nothing hostile can be rendered, in any field ---------------------------------

ATTACKS = [
    "x'; DROP TABLE ops.chargebacks; --",
    "CB-104501' OR '1'='1",
    "CB-104501'); DELETE FROM ops.chargebacks; --",
    "CB-104501\n; DROP TABLE x",
    "CB-104501 /* comment */",
    "CB-104501 -- comment",
    "$$ DELETE $$",
    "WON\\'; --",
    "CB-104501​",
    "CB-104501\u0000",
    "ＣＢ-104501",  # full-width look-alike letters
    "CB-١٠٤٥٠١",  # non-ASCII digits
    "249.99; DROP TABLE x",
    "249.99 OR 1=1",
    "%",
    "' ",
    "",
]


@pytest.mark.parametrize("attack", ATTACKS, ids=[repr(a)[:30] for a in ATTACKS])
@pytest.mark.parametrize(
    "location, field",
    [
        ("record", "case_id"),
        ("record", "merchant_id"),
        ("record", "amount"),
        ("record", "current_status"),
        ("shared", "new_status"),
        ("shared", "reason_code"),
    ],
)
def test_no_hostile_value_can_be_rendered_in_any_field(location, field, attack):
    data = extracted("E01")
    (data.records[0] if location == "record" else data.shared)[field] = fv(attack)

    with pytest.raises(SqlBuildError) as raised:
        build(data)

    # The refusal says which field is wrong, never what was in it
    assert not any(attack and attack in problem for problem in raised.value.problems)


# --- the building blocks -----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["case_id", "_x", "a1"])
def test_safe_identifiers_pass(name):
    assert ident(name) == name and qualified(f"ops.{name}") == f"ops.{name}"


@pytest.mark.parametrize(
    "name", ["Case", "case id", "a;b", "a--b", 'a"b', "", "1a", "a\n", "ops.a.b", "ops.a;b"]
)
def test_unsafe_identifiers_are_refused(name):
    with pytest.raises(ValueError):
        ident(name)
    with pytest.raises(ValueError):
        qualified(name)


def test_a_column_name_cannot_be_schema_qualified_but_a_table_name_must_be():
    with pytest.raises(ValueError):
        ident("ops.case_id")
    with pytest.raises(ValueError):
        qualified("chargebacks")


def test_literals_quote_text_and_leave_numbers_bare():
    text = next(f for f in CATEGORY.record_fields if f.name == "case_id")
    money = next(f for f in CATEGORY.record_fields if f.name == "amount")

    assert literal(text, "CB-104501") == "'CB-104501'"
    assert literal(money, "92.10") == "92.10"


def test_a_field_format_that_would_allow_a_quote_is_still_refused():
    loose = FieldDef(
        name="note",
        type=FieldType.STRING,
        role=FieldRole.GUARD,
        column="note",
        pattern="[A-Za-z' ]+",
    )

    assert loose.accepts("it's")
    with pytest.raises(ValueError):
        literal(loose, "it's")


def test_a_category_without_a_template_cannot_build():
    other = CATEGORY.model_copy(update={"template": "does_not_exist.sql.j2"})

    with pytest.raises(SqlBuildError, match="no SQL template"):
        build_script(other, extracted(), "run-1")
