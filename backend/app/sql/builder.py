"""Render the SQL script from validated values. Claude never writes SQL: code does.

A value reaches the script only through `literal`, which re-checks it against its field's
format. Table and column names come only from the category definition, and are checked again.
No email text appears anywhere in the script, not even in a comment: the header is made from
the category name, the row count and the run ID.
"""

import re
from pathlib import Path
from typing import Any

from jinja2 import FileSystemLoader, StrictUndefined, TemplateNotFound
from jinja2.sandbox import SandboxedEnvironment

from app.categories.definition import CategoryDefinition, FieldDef, FieldType
from app.models.fields import ExtractedData, FieldValue

TEMPLATES_DIR = Path(__file__).parent / "templates"
MAX_ROWS = 50

_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_IDENT = re.compile(r"[a-z_][a-z0-9_]*")
_QUALIFIED = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*")
# Narrower than any field format needs: no quote, backslash, semicolon or comment marker
_PLAIN_TEXT = re.compile(r"[A-Za-z0-9_. -]{1,100}")


class SqlBuildError(Exception):
    """The values cannot be turned into a script. The problems are safe to show (no values)."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def ident(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ValueError("unsafe column name")
    return name


def qualified(name: str) -> str:
    if not _QUALIFIED.fullmatch(name):
        raise ValueError("unsafe table name")
    return name


def literal(field: FieldDef, value: object) -> str:
    """The value as a SQL literal, or ValueError. Numbers stay bare; text is quoted."""
    if not field.accepts(value):
        raise ValueError("value does not match its format")
    text = str(value)
    if field.type is FieldType.MONEY:
        return text  # the money format allows digits and one dot only
    if not _PLAIN_TEXT.fullmatch(text):
        raise ValueError("value contains characters that are never allowed in a script")
    return "'" + text.replace("'", "''") + "'"


def expected_row_count(category: CategoryDefinition, extracted: ExtractedData) -> int:
    # The category's named rule; "record_count" is the only rule that exists
    return len(extracted.records)


def _value(group: dict[str, FieldValue], name: str) -> object:
    field = group.get(name)
    return None if field is None else field.value


def _environment() -> SandboxedEnvironment:
    return SandboxedEnvironment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        undefined=StrictUndefined,
        autoescape=False,  # SQL, not HTML: safety comes from `literal`, not from escaping
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def build_script(category: CategoryDefinition, extracted: ExtractedData, run_id: str) -> str:
    problems: list[str] = []
    if not _RUN_ID.fullmatch(run_id):
        problems.append("The run ID is not in a safe format.")
    records = extracted.records
    if not records:
        problems.append("There are no rows to change.")
    if len(records) > MAX_ROWS:
        problems.append(f"There are more than {MAX_ROWS} rows.")

    def checked(field: FieldDef, value: object, where: str) -> str | None:
        try:
            return literal(field, value)
        except ValueError:
            problems.append(f"{where}: {field.name} is not in the expected format.")
            return None

    key = category.key_field
    shared_changes: dict[str, str] = {}
    for field in category.shared_fields:
        if field.role.value != "change":
            continue
        value = _value(extracted.shared, field.name)
        if value is None:
            if field.required:
                problems.append(f"Shared: {field.name} is missing.")
        elif (rendered := checked(field, value, "Shared")) is not None:
            shared_changes[field.name] = rendered

    rows: list[dict[str, str]] = []
    key_literals: list[str] = []
    seen: set[str] = set()
    for number, record in enumerate(records[:MAX_ROWS], start=1):
        where = f"Row {number}"
        key_value = _value(record, key.name)
        rendered_key = checked(key, key_value, where) if key_value is not None else None
        if key_value is None:
            problems.append(f"{where}: {key.name} is missing.")
        if rendered_key is None:
            continue
        if rendered_key in seen:
            problems.append(f"{where}: {key.name} appears twice.")
            continue
        seen.add(rendered_key)
        key_literals.append(rendered_key)

        conditions = [f"{ident(key.column)} = {rendered_key}"]
        for guard in category.guard_fields:
            value = _value(record, guard.name)
            if value is not None and (rendered := checked(guard, value, where)) is not None:
                conditions.append(f"{ident(guard.column)} = {rendered}")

        assignments = []
        for change in category.change_fields:
            if change.name in shared_changes:
                rendered_change = shared_changes[change.name]
            elif (value := _value(record, change.name)) is not None:
                rendered_change = checked(change, value, where)
            else:
                continue
            if rendered_change is not None:
                assignments.append(f"{ident(change.column)} = {rendered_change}")
        if not assignments:
            problems.append(f"{where}: there is nothing to change.")
        assignments += [f"{ident(column)} = now()" for column in category.touch_columns]
        rows.append({"set": ", ".join(assignments), "where": " AND ".join(conditions)})

    if problems:
        raise SqlBuildError(list(dict.fromkeys(problems)))

    columns = dict.fromkeys(
        [
            key.column,
            *(g.column for g in category.guard_fields),
            *(c.column for c in category.change_fields),
            *category.touch_columns,
        ]
    )
    context: dict[str, Any] = {
        "run_id": run_id,
        "category": category.name,
        "row_count": len(rows),
        "table": qualified(category.target_table),
        "key_column": ident(key.column),
        "select_columns": ", ".join(ident(column) for column in columns),
        "key_list": ", ".join(key_literals),
        "rows": rows,
    }
    try:
        template = _environment().get_template(category.template)
    except TemplateNotFound:
        raise SqlBuildError(["There is no SQL template for this category yet."]) from None
    return template.render(context)
