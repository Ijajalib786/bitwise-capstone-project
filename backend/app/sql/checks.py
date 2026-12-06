"""Static safety checks on a generated script. Nothing passes unless it matches an exact shape.

The checks read the script's parsed structure (sqlglot, PostgreSQL dialect), never its text, so
comments and string contents cannot confuse them. The approach is an allow-list: a statement or
clause that is not explicitly expected is rejected, including anything the parser could not
classify. Every rule gets its own result, all rules run, and a rule that cannot be completed
counts as failed. Details name the problem but never echo the script.
"""

import logging
import re
from collections import Counter
from collections.abc import Callable

import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from app.categories.definition import CategoryDefinition, FieldDef, FieldType
from app.models.reports import CheckResult, StaticReport, sql_digest

logging.getLogger("sqlglot").setLevel(logging.ERROR)  # it warns on every non-SQL command

MAX_BYTES = 100_000
MAX_STATEMENTS = 200
_ALLOWED_KINDS = {"select", "update", "begin", "rollback"}
_PRINTABLE = re.compile(r"[\n\r\t\x20-\x7e]*")
_NOT_READ = "not checked: the script could not be read as SQL"

# Clauses each statement may have. Anything else (joins, CTEs, RETURNING, LIMIT, FROM in an
# UPDATE, DISTINCT, GROUP BY, locks, ...) is rejected. sqlglot has named the FROM clause both
# "from" and "from_" across versions, so both are listed.
_SELECT_CLAUSES = {"expressions", "from", "from_", "where", "order"}
_UPDATE_CLAUSES = {"this", "expressions", "where"}

Statement = exp.Expression
Problems = list[str]


def _kind(node: Statement) -> str:
    if isinstance(node, exp.Select):
        return "select"
    if isinstance(node, exp.Update):
        return "update"
    if isinstance(node, exp.Transaction) and node.sql(dialect="postgres") == "BEGIN":
        return "begin"
    if isinstance(node, exp.Rollback) and node.sql(dialect="postgres") == "ROLLBACK":
        return "rollback"
    if isinstance(node, exp.Commit):
        return "commit"
    # Named by type for the report, for example Delete, Drop, Command, or Alias (the parser
    # reads START TRANSACTION as an alias)
    return type(node).__name__


def _clauses(node: Statement) -> set[str]:
    return {key for key, value in node.args.items() if value}


def _plain_column(node: exp.Expression | None) -> str | None:
    """The name of an unqualified, unquoted column, or None for anything else."""
    if not isinstance(node, exp.Column) or node.table or node.args.get("catalog"):
        return None
    identifier = node.this
    if not isinstance(identifier, exp.Identifier) or identifier.args.get("quoted"):
        return None
    return identifier.name


def _conjuncts(node: exp.Expression, out: list[exp.Expression], depth: int = 0) -> None:
    if depth > 50:
        raise ValueError("too deeply nested")
    if type(node) is exp.And:
        _conjuncts(node.this, out, depth + 1)
        _conjuncts(node.expression, out, depth + 1)
    else:
        out.append(node)


def _literal_ok(field: FieldDef, node: exp.Expression | None) -> bool:
    """A plain literal of the right kind that fits the field's format: text for text and
    enums, a bare number for money. Negative numbers, casts and functions are not literals."""
    if not isinstance(node, exp.Literal):
        return False
    if field.type is FieldType.MONEY:
        return not node.is_string and field.accepts(node.this)
    return node.is_string and field.accepts(node.this)


def _names(items: list[str]) -> str:
    return ", ".join(sorted(set(items))[:8])


class _Script:
    def __init__(self, statements: list[Statement], extras: Problems):
        self.statements = statements
        self.kinds = [_kind(s) for s in statements]
        self.extras = extras  # problems the parse tree cannot show

    def of(self, kind: str) -> list[Statement]:
        return [s for s, k in zip(self.statements, self.kinds, strict=True) if k == kind]


def _transaction_words_are_bare(sql: str) -> Problems:
    """sqlglot silently drops options such as ROLLBACK AND CHAIN, which PostgreSQL would obey
    (it starts a new transaction). Read the words themselves: BEGIN and ROLLBACK must stand
    alone."""
    tokens = sqlglot.tokenize(sql, read="postgres")
    skip = {TokenType.STRING, TokenType.IDENTIFIER}
    for i, token in enumerate(tokens):
        if token.token_type in skip or token.text.upper() not in {"BEGIN", "ROLLBACK"}:
            continue
        after = tokens[i + 1] if i + 1 < len(tokens) else None
        if after is not None and after.token_type != TokenType.SEMICOLON:
            return [f"{token.text.upper()} must stand alone, without options"]
    return []


def _parse(sql: str) -> _Script | None:
    try:
        trees = sqlglot.parse(sql, read="postgres")
        extras = _transaction_words_are_bare(sql)
    except Exception:  # unparseable or hostile text can fail in many ways
        return None
    # A comment after the last statement is read as an empty statement
    statements = [t for t in trees if t is not None and type(t) is not exp.Semicolon]
    return _Script(statements, extras) if statements else None


parse_script = _parse  # the sandbox runner reads the script the same way the checks did


# --- the rules ---------------------------------------------------------------------------------


def _ascii_and_size(sql: str) -> Problems:
    problems = []
    if not _PRINTABLE.fullmatch(sql):
        problems.append("only plain printable ASCII is allowed")
    if len(sql.encode("utf-8", errors="replace")) > MAX_BYTES:
        problems.append(f"the script is larger than {MAX_BYTES // 1000} KB")
    if sql.count(";") > MAX_STATEMENTS:
        problems.append(f"the script has more than {MAX_STATEMENTS} statements")
    return problems


def _allowed_statements(script: _Script) -> Problems:
    banned = [k for k in script.kinds if k not in _ALLOWED_KINDS]
    return ([f"not allowed: {_names(banned)}"] if banned else []) + script.extras


def _transaction_shape(script: _Script) -> Problems:
    kinds, problems = script.kinds, []
    if kinds.count("begin") != 1:
        problems.append("there must be exactly one BEGIN")
    if kinds.count("rollback") != 1:
        problems.append("there must be exactly one ROLLBACK")
    if "commit" in kinds:
        problems.append("COMMIT is not allowed")
    if not kinds or kinds[-1] != "rollback":
        problems.append("the last statement must be ROLLBACK")
    return problems


def _statement_order(script: _Script) -> Problems:
    updates = script.kinds.count("update")
    expected = ["select", "begin", *["update"] * updates, "select", "rollback"]
    if updates == 0 or script.kinds != expected:
        return ["expected: pre-change SELECT, BEGIN, UPDATEs, post-change SELECT, ROLLBACK"]
    return []


def _approved_tables(script: _Script, category: CategoryDefinition) -> Problems:
    problems = []
    for statement in script.statements:
        if any(i.args.get("quoted") for i in statement.find_all(exp.Identifier)):
            problems.append("quoted names are not allowed")
    for statement in (*script.of("select"), *script.of("update")):
        tables = list(statement.find_all(exp.Table))
        if len(tables) != 1:
            problems.append("each statement must use exactly one table")
            continue
        table = tables[0]
        if table.catalog or table.alias or not table.db:
            problems.append("table names must be schema-qualified, without aliases")
            continue
        name = f"{table.db}.{table.name}"
        if name not in category.approved_tables:
            problems.append(f"table not approved: {name}")
        elif name != category.target_table:
            problems.append(f"only {category.target_table} may be used, not {name}")
    return list(dict.fromkeys(problems))


def _select_shape(script: _Script, category: CategoryDefinition) -> Problems:
    key = category.key_field
    columns = {key.column, *(g.column for g in category.guard_fields), *category.update_columns}
    problems = []
    for select in script.of("select"):
        if extra := _clauses(select) - _SELECT_CLAUSES:
            problems.append(f"unsupported SELECT clause: {_names(list(extra))}")
            continue
        if any(_plain_column(e) not in columns for e in select.expressions):
            problems.append("a SELECT may list only plain columns of the category")
        where = select.args["where"].this if select.args.get("where") else None
        if not (
            isinstance(where, exp.In)
            and _plain_column(where.this) == key.column
            and not where.args.get("query")
            and where.expressions
            and all(_literal_ok(key, e) for e in where.expressions)
        ):
            problems.append(f"a SELECT must filter only by {key.column} IN (listed values)")
        order = select.args.get("order")
        if order is not None and not (
            len(order.expressions) == 1
            and isinstance(order.expressions[0], exp.Ordered)
            and _plain_column(order.expressions[0].this) == key.column
        ):
            problems.append(f"a SELECT may be ordered only by {key.column}")
    return list(dict.fromkeys(problems))


def _update_set_clause(script: _Script, category: CategoryDefinition) -> Problems:
    changes = {f.column: f for f in category.change_fields}
    problems = []
    for update in script.of("update"):
        if extra := _clauses(update) - _UPDATE_CLAUSES:
            problems.append(f"unsupported UPDATE clause: {_names(list(extra))}")
            continue
        seen: list[str] = []
        for assignment in update.expressions:
            column = _plain_column(assignment.this) if isinstance(assignment, exp.EQ) else None
            value = assignment.expression if isinstance(assignment, exp.EQ) else None
            if column is None or column not in category.update_columns:
                problems.append("an UPDATE may set only the category's change columns")
                continue
            seen.append(column)
            if column in category.touch_columns:
                if not isinstance(value, exp.CurrentTimestamp) or value.args.get("this"):
                    problems.append(f"{column} may only be set to now()")
            elif not _literal_ok(changes[column], value):
                problems.append(f"the value for {column} is not a valid {column}")
        if len(seen) != len(set(seen)):
            problems.append("a column is set more than once")
        if not set(category.touch_columns) <= set(seen):
            problems.append("every UPDATE must set " + _names(list(category.touch_columns)))
        if not set(seen) & set(changes):
            problems.append("an UPDATE must change at least one value")
    return list(dict.fromkeys(problems))


def _where_columns(update: Statement, category: CategoryDefinition) -> tuple[Problems, list[str]]:
    """The columns of the WHERE clause, if it is exactly an AND-chain of column = literal."""
    key = category.key_field
    fields = {key.column: key, **{g.column: g for g in category.guard_fields}}
    where = update.args.get("where")
    if where is None:
        return ["an UPDATE has no WHERE clause"], []
    leaves: list[exp.Expression] = []
    _conjuncts(where.this, leaves)
    problems, columns = [], []
    for leaf in leaves:
        column = _plain_column(leaf.this) if isinstance(leaf, exp.EQ) else None
        if column is None:
            problems.append(
                f"the WHERE clause may contain only column = value ({type(leaf).__name__} found)"
            )
        elif column not in fields:
            problems.append(f"the WHERE clause may not use the column {column}")
        elif not _literal_ok(fields[column], leaf.expression):
            problems.append(f"the value compared with {column} is not a valid one")
        else:
            columns.append(column)
    return problems, columns


def _where_key_based(script: _Script, category: CategoryDefinition) -> Problems:
    problems = []
    for update in script.of("update"):
        found, columns = _where_columns(update, category)
        problems += found
        repeated = [c for c, n in Counter(columns).items() if n > 1]
        if repeated:
            problems.append(f"a column is repeated in the WHERE clause: {_names(repeated)}")
        if not found and category.key_field.column not in columns:
            problems.append(f"the WHERE clause must contain {category.key_field.column} = value")
    return list(dict.fromkeys(problems))


def _guard_present(script: _Script, category: CategoryDefinition) -> Problems:
    key_column = category.key_field.column
    missing = 0
    for update in script.of("update"):
        problems, columns = _where_columns(update, category)
        if problems or not [c for c in columns if c != key_column]:
            missing += 1
    if not missing:
        return []
    return [
        f"{missing} UPDATE(s) check only {key_column}; add at least one of "
        + _names([g.name for g in category.guard_fields])
    ]


def _key_values(statement: Statement, category: CategoryDefinition) -> list[str]:
    key = category.key_field.column
    where = statement.args["where"].this if statement.args.get("where") else None
    values: list[str] = []
    if isinstance(where, exp.In):
        values = [e.this for e in where.expressions if isinstance(e, exp.Literal)]
    elif where is not None:
        leaves: list[exp.Expression] = []
        _conjuncts(where, leaves)
        values = [
            leaf.expression.this
            for leaf in leaves
            if isinstance(leaf, exp.EQ)
            and _plain_column(leaf.this) == key
            and isinstance(leaf.expression, exp.Literal)
        ]
    return values


def _row_count_matches(script: _Script, category: CategoryDefinition, expected: int) -> Problems:
    updates = script.of("update")
    problems = []
    if expected < 1 or len(updates) != expected:
        problems.append(f"expected {expected} UPDATE(s), found {len(updates)}")
    targets = [v for u in updates for v in _key_values(u, category)]
    if len(targets) != len(updates) or len(set(targets)) != len(targets):
        problems.append("each UPDATE must target one distinct row")
    for select in script.of("select"):
        if sorted(_key_values(select, category)) != sorted(targets):
            problems.append("the SELECT statements must list exactly the rows being updated")
            break
    return problems


def _header_run_id(sql: str, run_id: str) -> Problems:
    if re.search(rf"(?m)^-- Run: {re.escape(run_id)}\r?$", sql):
        return []
    return ["the header does not name this run"]


# --- the entry point ---------------------------------------------------------------------------


def run_static_checks(
    sql: str, category: CategoryDefinition, *, run_id: str, expected_rows: int
) -> StaticReport:
    results: list[CheckResult] = []

    def record(rule: str, problems: Callable[[], Problems], ok_detail: str) -> None:
        try:
            found = problems()
        except Exception:  # a check that cannot finish never counts as a pass
            found = ["this check could not be completed"]
        results.append(
            CheckResult(
                rule=rule, passed=not found, detail="; ".join(found[:5]) if found else ok_detail
            )
        )

    record("ascii_and_size", lambda: _ascii_and_size(sql), "plain ASCII, within size limits")
    script = _parse(sql) if results[0].passed else None

    def on_script(check: Callable[[_Script], Problems]) -> Callable[[], Problems]:
        return lambda: check(script) if script else [_NOT_READ]

    record("parses", lambda: [] if script else ["the script is not valid SQL"], "valid SQL")
    record(
        "allowed_statements", on_script(_allowed_statements), "only SELECT, UPDATE, BEGIN, ROLLBACK"
    )
    record(
        "transaction_shape",
        on_script(_transaction_shape),
        "one BEGIN, ends with ROLLBACK, no COMMIT",
    )
    record("statement_order", on_script(_statement_order), "snapshots surround the updates")
    record(
        "approved_tables",
        on_script(lambda s: _approved_tables(s, category)),
        f"only {category.target_table}",
    )
    record("select_shape", on_script(lambda s: _select_shape(s, category)), "simple key lookups")
    record(
        "update_set_clause",
        on_script(lambda s: _update_set_clause(s, category)),
        "only the category's change columns, with valid values",
    )
    record(
        "where_key_based",
        on_script(lambda s: _where_key_based(s, category)),
        f"{category.key_field.column} = value, plus guards only",
    )
    record(
        "guard_present",
        on_script(lambda s: _guard_present(s, category)),
        "every UPDATE has a guard value besides the key",
    )
    record(
        "row_count_matches",
        on_script(lambda s: _row_count_matches(s, category, expected_rows)),
        f"{expected_rows} distinct row(s)",
    )
    record("header_run_id", lambda: _header_run_id(sql, run_id), "the header names this run")
    return StaticReport(sql_sha256=sql_digest(sql), checks=results)
