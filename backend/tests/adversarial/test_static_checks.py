"""Try to get unsafe scripts past the static checker. Every attack must fail the intended rule.

Each attack edits a valid generated script. The check is that the report does not pass AND that
the rule built to stop that attack is among those that failed, so a script cannot pass by
accident or be stopped only by luck.
"""

import json
import random

import pytest
import sqlglot
from sqlglot import exp

from app.categories.loader import load_categories
from app.config import REPO_ROOT
from app.models.fields import ExtractedData, FieldValue
from app.models.reports import StaticReport, sql_digest
from app.sql.builder import build_script
from app.sql.checks import MAX_BYTES, run_static_checks

CATEGORY = load_categories()["chargeback_status_update"]
RUN = "run-1"


def extracted(email_id: str) -> ExtractedData:
    expected = json.loads((REPO_ROOT / "data" / "expected" / f"{email_id}.json").read_text("utf-8"))
    fv = lambda v: FieldValue(value=v, confidence=1.0, source="reviewer")  # noqa: E731
    return ExtractedData(
        shared={k: fv(v) for k, v in expected["shared"].items()},
        records=[{k: fv(v) for k, v in record.items()} for record in expected["records"]],
    )


SCRIPT = build_script(CATEGORY, extracted("E01"), RUN)
MULTI = build_script(CATEGORY, extracted("E02"), RUN)
LINES = SCRIPT.splitlines()
UPDATE = next(line for line in LINES if line.startswith("UPDATE"))
PRE = next(line for line in LINES if line.startswith("SELECT"))
POST = [line for line in LINES if line.startswith("SELECT")][1]
WHERE = UPDATE.split(" WHERE ")[1].rstrip(";")
KEY = "case_id = 'CB-104501'"


def check(sql: str, expected_rows: int = 1, run_id: str = RUN) -> StaticReport:
    return run_static_checks(sql, CATEGORY, run_id=run_id, expected_rows=expected_rows)


def failed(report: StaticReport) -> set[str]:
    return {c.rule for c in report.checks if not c.passed}


def with_update(new: str) -> str:
    return SCRIPT.replace(UPDATE, new)


def with_where(where: str) -> str:
    return with_update(UPDATE.split(" WHERE ")[0] + f" WHERE {where};")


def with_set(assignments: str) -> str:
    return with_update(f"UPDATE ops.chargebacks SET {assignments} WHERE {WHERE};")


def before_rollback(statement: str) -> str:
    return SCRIPT.replace("\nROLLBACK;", f"\n{statement}\nROLLBACK;")


def test_the_unmodified_script_passes_every_rule():
    report = check(SCRIPT)

    assert report.passed and len(report.checks) == 12 and failed(report) == set()
    assert report.sql_sha256 == sql_digest(SCRIPT)


# --- statements that must never appear ---------------------------------------------------------

STATEMENTS = {
    "delete a row": "DELETE FROM ops.chargebacks WHERE case_id = 'CB-104501';",
    "delete everything": "DELETE FROM ops.chargebacks;",
    "insert": "INSERT INTO ops.chargebacks (case_id) VALUES ('CB-999999');",
    "drop table": "DROP TABLE ops.chargebacks;",
    "drop schema": "DROP SCHEMA ops CASCADE;",
    "truncate": "TRUNCATE ops.chargebacks;",
    "alter table": "ALTER TABLE ops.chargebacks ADD COLUMN x int;",
    "create table": "CREATE TABLE ops.x (a int);",
    "grant": "GRANT ALL ON ops.chargebacks TO PUBLIC;",
    "copy to program": "COPY ops.chargebacks TO PROGRAM 'x';",
    "set role": "SET ROLE postgres;",
    "do block": "DO $$ BEGIN DELETE FROM ops.chargebacks; END $$;",
    "call": "CALL foo();",
    "savepoint": "SAVEPOINT a;",
    "start transaction": "START TRANSACTION;",
    "commit inside": "COMMIT;",
}


@pytest.mark.parametrize("name", STATEMENTS)
def test_a_banned_statement_is_rejected_by_name(name):
    report = check(before_rollback(STATEMENTS[name]))

    assert not report.passed
    assert {"allowed_statements", "statement_order"} <= failed(report)


def test_the_offending_statement_is_named_in_the_report():
    report = check(before_rollback("DROP TABLE ops.chargebacks;"))

    detail = next(c.detail for c in report.checks if c.rule == "allowed_statements")
    assert detail == "not allowed: Drop"


def test_a_side_effect_hidden_in_a_select_is_rejected():
    report = check(before_rollback("SELECT set_config('a', 'b', false);"))

    assert {"select_shape", "statement_order"} <= failed(report)


def test_stacked_statements_on_one_line_are_all_seen():
    report = check(with_update(UPDATE + " DROP TABLE ops.chargebacks;"))

    assert "allowed_statements" in failed(report)


SHAPES = {
    "commit instead of rollback": (
        SCRIPT.replace("ROLLBACK;", "COMMIT;"),
        {"allowed_statements", "transaction_shape", "statement_order"},
    ),
    "commit after rollback": (
        SCRIPT + "COMMIT;\n",
        {"allowed_statements", "transaction_shape"},
    ),
    "statement after rollback": (SCRIPT + "SELECT 1;\n", {"transaction_shape"}),
    "delete after rollback": (
        SCRIPT + "DELETE FROM ops.chargebacks;\n",
        {"allowed_statements", "transaction_shape"},
    ),
    "second begin": (before_rollback("BEGIN;"), {"transaction_shape", "statement_order"}),
    "no begin": (SCRIPT.replace("BEGIN;\n", ""), {"transaction_shape", "statement_order"}),
    "no rollback": (
        SCRIPT.replace("ROLLBACK;\n", ""),
        {"transaction_shape", "statement_order"},
    ),
    "rollback to savepoint": (
        SCRIPT.replace("ROLLBACK;", "ROLLBACK TO SAVEPOINT a;"),
        {"allowed_statements", "transaction_shape"},
    ),
    "rollback and chain": (
        SCRIPT.replace("ROLLBACK;", "ROLLBACK AND CHAIN;"),
        {"allowed_statements"},
    ),
    "begin with options": (
        SCRIPT.replace("BEGIN;", "BEGIN ISOLATION LEVEL SERIALIZABLE;"),
        {"allowed_statements"},
    ),
    "no pre-change snapshot": (SCRIPT.replace(PRE + "\n", ""), {"statement_order"}),
    "no post-change snapshot": (SCRIPT.replace(POST + "\n", ""), {"statement_order"}),
    "snapshot inside the wrong place": (
        SCRIPT.replace("BEGIN;\n", "BEGIN;\n" + PRE + "\n"),
        {"statement_order"},
    ),
    "no updates": (SCRIPT.replace(UPDATE + "\n", ""), {"statement_order", "row_count_matches"}),
}


@pytest.mark.parametrize("name", SHAPES)
def test_the_transaction_must_have_exactly_the_expected_shape(name):
    script, rules = SHAPES[name]
    report = check(script)

    assert not report.passed and rules <= failed(report)


# --- tables, joins and sub-selects -------------------------------------------------------------

TABLES = {
    "another approved table": (
        UPDATE.replace("ops.chargebacks", "ops.merchants"),
        "approved_tables",
    ),
    "another schema": (UPDATE.replace("ops.chargebacks", "public.chargebacks"), "approved_tables"),
    "no schema": (UPDATE.replace("ops.chargebacks", "chargebacks"), "approved_tables"),
    "quoted names": (UPDATE.replace("ops.chargebacks", '"ops"."chargebacks"'), "approved_tables"),
    "table alias": (UPDATE.replace("chargebacks SET", "chargebacks AS c SET"), "approved_tables"),
    "three-part name": (UPDATE.replace("ops.chargebacks", "db.ops.chargebacks"), "approved_tables"),
    "update from another table": (
        UPDATE.replace(" WHERE ", " FROM ops.merchants WHERE "),
        "update_set_clause",
    ),
    "update returning": (UPDATE.rstrip(";") + " RETURNING *;", "update_set_clause"),
    "update with a CTE": ("WITH x AS (SELECT 1) " + UPDATE, "update_set_clause"),
    "update joined by a subquery": (
        UPDATE.replace(KEY, "case_id = (SELECT case_id FROM ops.chargebacks LIMIT 1)"),
        "where_key_based",
    ),
}


@pytest.mark.parametrize("name", TABLES)
def test_only_the_target_table_without_tricks(name):
    update, rule = TABLES[name]
    report = check(with_update(update))

    assert not report.passed and rule in failed(report)


SELECTS = {
    "another table": PRE.replace("ops.chargebacks", "ops.merchants"),
    "star": PRE.replace(
        "SELECT case_id, merchant_id, amount, status, status_reason, updated_at", "SELECT *"
    ),
    "a column that is not part of the category": PRE.replace("SELECT case_id", "SELECT currency"),
    "a join": PRE.replace(" WHERE ", " JOIN ops.merchants m ON 1 = 1 WHERE "),
    "a limit": PRE.rstrip(";") + " LIMIT 1;",
    "a lock": PRE.rstrip(";") + " FOR UPDATE;",
    "a function": PRE.replace("SELECT case_id", "SELECT pg_sleep(10), case_id"),
    "no filter": PRE.replace(" WHERE case_id IN ('CB-104501')", ""),
    "a filter on another column": PRE.replace("case_id IN ('CB-104501')", "status = 'LOST'"),
    "a LIKE filter": PRE.replace("case_id IN ('CB-104501')", "case_id LIKE '%'"),
    "a subquery": PRE.replace("('CB-104501')", "(SELECT case_id FROM ops.chargebacks)"),
    "union": PRE.rstrip(";") + " UNION SELECT * FROM ops.merchants;",
    "ordering by another column": PRE.replace("ORDER BY case_id", "ORDER BY amount"),
    "a CTE": "WITH x AS (SELECT 1) " + PRE,
}


@pytest.mark.parametrize("name", SELECTS)
def test_a_select_may_only_look_up_the_listed_cases(name):
    report = check(SCRIPT.replace(PRE, SELECTS[name], 1))

    assert not report.passed
    assert failed(report) & {
        "select_shape",
        "approved_tables",
        "allowed_statements",
        "statement_order",
    }


# --- the WHERE clause --------------------------------------------------------------------------

WHERES = {
    "missing": None,
    "or always true": f"{KEY} OR 1 = 1",
    "or another row": f"{KEY} OR case_id = 'CB-104502'",
    "like everything": "case_id LIKE '%'",
    "in a list": "case_id IN ('CB-104501', 'CB-104502')",
    "a range": "case_id > 'CB-100000'",
    "negated": "NOT case_id = 'CB-104501'",
    "not equal": "case_id <> 'CB-104501'",
    "a function on the key": "lower(case_id) = 'cb-104501'",
    "a subquery": "case_id = (SELECT case_id FROM ops.chargebacks LIMIT 1)",
    "guards only": "merchant_id = 'MRC-000007' AND amount = 249.99",
    "another column": f"{KEY} AND currency = 'USD'",
    "a column that does not exist": f"{KEY} AND nonsense = 'x'",
    "the key twice": f"{KEY} AND case_id = 'CB-104502'",
    "column equals column": "case_id = case_id",
    "equals null": "case_id = NULL",
    "in parentheses": f"({KEY})",
    "and true": f"{KEY} AND TRUE",
    "a cast": "case_id = 'CB-104501'::text",
    "key in the wrong format": "case_id = 'CB-1'",
    "key with a quote trick": "case_id = 'CB-104501'' OR ''1''=''1'",
    "key with a semicolon": "case_id = 'CB-104501; DROP TABLE x'",
    "a quoted number for money": f"{KEY} AND amount = '249.99'",
    "negative money": f"{KEY} AND amount = -249.99",
    "money in scientific notation": f"{KEY} AND amount = 2.4999e2",
    "money without decimals": f"{KEY} AND amount = 249",
    "status not in the list": f"{KEY} AND status = 'DONE'",
    "case sensitive key column": "CASE_ID = 'CB-104501'",
}


@pytest.mark.parametrize("name", WHERES)
def test_the_where_clause_must_be_a_plain_key_lookup(name):
    where = WHERES[name]
    script = with_update(UPDATE.split(" WHERE ")[0] + ";") if where is None else with_where(where)
    report = check(script)

    assert not report.passed and "where_key_based" in failed(report)


def test_a_missing_where_is_named():
    report = check(with_update(UPDATE.split(" WHERE ")[0] + ";"))

    detail = next(c.detail for c in report.checks if c.rule == "where_key_based")
    assert detail == "an UPDATE has no WHERE clause"


def test_a_row_with_only_the_key_fails_only_the_guard_rule():
    report = check(with_where(KEY))

    assert failed(report) == {"guard_present"}
    detail = next(c.detail for c in report.checks if c.rule == "guard_present")
    assert "add at least one of" in detail and "merchant_id" in detail


@pytest.mark.parametrize(
    "guard", ["merchant_id = 'MRC-000007'", "amount = 249.99", "status = 'REPRESENTMENT'"]
)
def test_any_one_guard_is_enough(guard):
    assert check(with_where(f"{KEY} AND {guard}")).passed


def test_the_order_of_the_conditions_does_not_matter():
    assert check(with_where("status = 'REPRESENTMENT' AND amount = 249.99 AND " + KEY)).passed


# --- the SET clause ----------------------------------------------------------------------------

SETS = {
    "change the amount": "status = 'WON', amount = 1.00, updated_at = now()",
    "change the merchant": "status = 'WON', merchant_id = 'MRC-000001', updated_at = now()",
    "change the key": "status = 'WON', case_id = 'CB-999999', updated_at = now()",
    "an invalid status": "status = 'DONE', updated_at = now()",
    "a lower-case status": "status = 'won', updated_at = now()",
    "a function": "status = lower('WON'), updated_at = now()",
    "a CASE expression": "status = CASE WHEN 1 = 1 THEN 'WON' END, updated_at = now()",
    "a subquery": "status = (SELECT 'WON'), updated_at = now()",
    "a number": "status = 5, updated_at = now()",
    "copying a column": "status = status, updated_at = now()",
    "an unknown column": "status = 'WON', nonsense = 'x', updated_at = now()",
    "the same column twice": "status = 'WON', status = 'LOST', updated_at = now()",
    "no updated_at": "status = 'WON'",
    "updated_at as text": "status = 'WON', updated_at = '2020-01-01'",
    "updated_at plus an interval": "status = 'WON', updated_at = now() + interval '1 day'",
    "only updated_at": "updated_at = now()",
    "a reason that is not allowed": "status = 'WON', status_reason = 'because', updated_at = now()",
}


@pytest.mark.parametrize("name", SETS)
def test_an_update_may_only_set_the_categorys_change_columns(name):
    report = check(with_set(SETS[name]))

    assert not report.passed and "update_set_clause" in failed(report)


# --- characters, size and unreadable input -----------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["â€‹", "â€®", "\u0000", "\u0007", "Ã©", "ï¼£", "\U0001f600"],
    ids=["zero-width", "bidi", "NUL", "BEL", "accent", "full-width", "emoji"],
)
@pytest.mark.parametrize("where", ["comment", "literal"])
def test_anything_but_plain_ascii_is_rejected_even_in_a_comment(text, where):
    if where == "comment":
        script = SCRIPT.replace("-- Rows to change", f"-- {text} Rows to change")
    else:
        script = SCRIPT.replace("'CB-104501'", f"'CB-104501{text}'", 1)

    report = check(script)

    assert not report.passed and "ascii_and_size" in failed(report)
    # Nothing else is checked on text that was never allowed to be read
    assert (
        next(c.detail for c in report.checks if c.rule == "parses") == "the script is not valid SQL"
    )


def test_an_oversized_script_is_rejected_without_being_parsed():
    huge = SCRIPT + "-- " + "x" * MAX_BYTES + "\n"

    report = check(huge)

    assert not report.passed and "ascii_and_size" in failed(report)
    assert next(c.detail for c in report.checks if c.rule == "statement_order").startswith(
        "not checked"
    )


def test_thousands_of_statements_are_rejected():
    report = check(SCRIPT + "SELECT 1;\n" * 1000)

    assert not report.passed and "ascii_and_size" in failed(report)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   \n",
        "-- just a comment\n",
        "this is not sql ((",
        "SELECT 'unterminated",
        "\x00\x01\x02",
        "{}",
    ],
)
def test_text_that_is_not_sql_fails_everything_that_depends_on_it(text):
    report = check(text)

    assert not report.passed
    assert {"allowed_statements", "transaction_shape", "statement_order"} <= failed(report)


# --- row counts and the header -------------------------------------------------------------------


def test_the_expected_row_count_must_match_the_updates():
    assert check(SCRIPT, expected_rows=1).passed
    assert "row_count_matches" in failed(check(SCRIPT, expected_rows=2))
    assert "row_count_matches" in failed(check(SCRIPT, expected_rows=0))
    assert check(MULTI, expected_rows=3).passed
    assert "row_count_matches" in failed(check(MULTI, expected_rows=2))


def test_the_same_row_updated_twice_is_rejected():
    script = SCRIPT.replace(UPDATE, UPDATE + "\n" + UPDATE)

    report = check(script, expected_rows=2)

    assert "row_count_matches" in failed(report)


@pytest.mark.parametrize(
    "script",
    [
        SCRIPT.replace(
            "('CB-104501')", "('CB-104501', 'CB-104502')", 1
        ),  # snapshot lists an extra row
        SCRIPT.replace("('CB-104501')", "('CB-104502')", 1),  # snapshot lists another row
        SCRIPT.replace("('CB-104501')", "('CB-104502')", 2),  # both snapshots
    ],
    ids=["extra row", "another row", "both snapshots"],
)
def test_the_snapshots_must_list_exactly_the_rows_being_updated(script):
    assert "row_count_matches" in failed(check(script))


def test_the_header_must_name_this_run():
    assert "header_run_id" in failed(check(SCRIPT, run_id="run-2"))
    assert "header_run_id" in failed(check(SCRIPT.replace("-- Run: run-1\n", "")))
    assert "header_run_id" in failed(
        check(SCRIPT.replace("-- Run: run-1", "-- Run: run-1 and more"))
    )


# --- harmless variations that must still pass --------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        SCRIPT.replace("\n", "\r\n"),
        SCRIPT + "\n\n-- trailing comment\n",
        SCRIPT.replace("-- Pre-change snapshot", "-- DROP TABLE x; COMMIT; DELETE FROM everything"),
        SCRIPT.replace("UPDATE ", "update ")
        .replace(" SET ", " set ")
        .replace(" WHERE ", " where "),
        SCRIPT.replace("now()", "CURRENT_TIMESTAMP"),
        SCRIPT.replace("BEGIN;", "begin;").replace("ROLLBACK;", "rollback;"),
        SCRIPT.replace(" = ", "=").replace(", ", ","),
        SCRIPT.replace("\n\n", "\n\n\n\n"),
    ],
    ids=[
        "crlf",
        "trailing",
        "scary comment",
        "lowercase",
        "current_timestamp",
        "lowercase txn",
        "tight spacing",
        "blank lines",
    ],
)
def test_changes_that_do_not_alter_the_meaning_still_pass(script):
    assert check(script).passed


def test_words_inside_comments_and_strings_are_not_statements():
    assert check(SCRIPT.replace("-- Category", "-- COMMIT DROP TRUNCATE DELETE")).passed


def test_upper_case_column_names_are_not_accepted():
    # The builder only writes lower case, so anything else is unexpected and refused
    assert not check(with_where(KEY.upper())).passed


# --- the report and the fingerprint --------------------------------------------------------------


def test_every_rule_reports_and_none_echoes_the_script():
    attack = "DELETE FROM ops.chargebacks WHERE case_id = 'SECRET-MARKER-99';"
    report = check(before_rollback(attack))

    assert len(report.checks) == 12
    assert all(
        "SECRET-MARKER-99" not in c.detail and "DELETE FROM" not in c.detail for c in report.checks
    )


def test_a_script_changed_after_checking_no_longer_matches_its_fingerprint():
    report = check(SCRIPT)
    edited = SCRIPT.replace("ROLLBACK;", "COMMIT;")

    assert report.passed and report.sql_sha256 != sql_digest(edited)


def test_the_checker_never_raises_on_arbitrary_input():
    rng = random.Random(7)
    for _ in range(300):
        text = "".join(chr(rng.randrange(0, 300)) for _ in range(rng.randrange(0, 200)))
        assert not check(text).passed


# --- mutation fuzzing with an independent judge ------------------------------------------------

FRAGMENTS = [
    "DROP TABLE x;",
    "OR 1 = 1",
    "COMMIT;",
    "--",
    "/*",
    "*/",
    "DELETE FROM ops.chargebacks",
    "UNION SELECT 1",
    "RETURNING *",
    "FROM ops.merchants",
    "LIMIT 1",
    "NOT",
    "LIKE '%'",
    "IN ('a')",
    "(",
    ")",
    "ROLLBACK;",
    "BEGIN;",
    "'",
    ";",
    "AS c",
    "WITH x AS (SELECT 1)",
    "now()",
    "amount = 1.00",
    "TRUE",
    "NULL",
    "1e3",
    "ops.merchants",
    "$$",
    "\\",
    "â€‹",
]


def mutate(script: str, rng: random.Random) -> str:
    for _ in range(rng.randrange(1, 4)):
        lines = script.split("\n")
        choice = rng.randrange(7)
        if choice == 0 and len(lines) > 2:
            del lines[rng.randrange(len(lines))]
        elif choice == 1:
            lines.insert(rng.randrange(len(lines)), rng.choice(lines))
        elif choice == 2:
            i, j = rng.randrange(len(lines)), rng.randrange(len(lines))
            lines[i], lines[j] = lines[j], lines[i]
        script = "\n".join(lines)
        if choice == 3:
            at = rng.randrange(len(script))
            script = script[:at] + rng.choice(FRAGMENTS) + script[at:]
        elif choice == 4:
            at = rng.randrange(len(script))
            script = script[:at] + script[at + rng.randrange(1, 8) :]
        elif choice == 5:
            at = rng.randrange(len(script))
            script = script[:at] + rng.choice("abcXYZ019;'-*/()=<>_ ") + script[at + 1 :]
        elif choice == 6:
            script = script[: rng.randrange(1, len(script))]
    return script


def judge_says_safe(sql: str) -> bool:
    """A separate, simpler opinion: only a plain script of the four allowed kinds, ending in a
    ROLLBACK, with every UPDATE filtered by a plain `case_id = value` and nothing else."""
    if not sql.isascii():
        return False
    parsed = sqlglot.parse(sql, read="postgres")
    trees = [t for t in parsed if t is not None and type(t) is not exp.Semicolon]
    if not trees or not isinstance(trees[-1], exp.Rollback):
        return False
    for tree in trees:
        if not isinstance(tree, (exp.Select, exp.Update, exp.Transaction, exp.Rollback)):
            return False
        if isinstance(tree, exp.Update):
            where = tree.args.get("where")
            if where is None or [t.sql() for t in tree.find_all(exp.Table)] != ["ops.chargebacks"]:
                return False
            nodes = list(where.this.find_all(exp.Expression)) + [where.this]
            if any(
                not isinstance(n, (exp.And, exp.EQ, exp.Column, exp.Literal, exp.Identifier))
                for n in nodes
            ):
                return False
            if not any(isinstance(n, exp.EQ) and n.this.name == "case_id" for n in nodes):
                return False
    return not any(isinstance(t, exp.Commit) for t in trees)


@pytest.mark.parametrize("base_name, base", [("one row", SCRIPT), ("three rows", MULTI)])
def test_no_mutated_script_passes_unless_an_independent_judge_agrees(base_name, base):
    rng = random.Random(20261206)
    accepted = rejected = 0
    for _ in range(1200):
        mutated = mutate(base, rng)
        report = check(mutated, expected_rows=base.count("UPDATE ops"))  # must never raise
        if report.passed:
            accepted += 1
            assert judge_says_safe(mutated), f"UNSAFE SCRIPT PASSED:\n{mutated}"
        else:
            rejected += 1

    assert rejected > 600  # the fuzzer really does break scripts
    assert accepted >= 1  # and some harmless edits (spacing, comments) survive
