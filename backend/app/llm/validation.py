"""Deterministic checks on what Claude extracted.

Claude's answer is untrusted. A problem **flags** the value, with a note for the reviewer; this
module never silently fixes or drops a value (except fields the category does not define,
which are removed and reported). Values that fail their format are kept so the reviewer can
see and correct them, but they can never reach SQL: Phase 4 refuses them.
"""

import re

from app.categories.definition import CategoryDefinition, FieldDef, FieldType
from app.models.fields import ExtractedData, FieldValue

MAX_RECORDS = 50
_SOURCE = re.compile(r"text|image:([1-9][0-9]*)")
# Not part of a longer number or a date such as 2026.11.23; a full stop ending a sentence is fine
_MONEY_IN_TEXT = re.compile(r"(?<![\d.,])\d{1,10}\.\d{2}(?!\d|\.\d)")


def _flag(field: FieldValue, reasons: list[str]) -> FieldValue:
    # A value checked again after an edit elsewhere must not collect the same reason twice
    kept = [field.note] if field.note else []
    kept += [r for r in reasons if not field.note or r not in field.note]
    note = " | ".join(kept)
    return field.model_copy(update={"flagged": True, "note": note})


def _check_field(
    field: FieldValue, definition: FieldDef, *, image_count: int, threshold: float
) -> list[str]:
    reasons: list[str] = []
    if field.value is None:
        if definition.required:
            reasons.append("required value was not found")
        elif field.confidence < threshold and field.note:
            reasons.append("not found or unreadable")
        return reasons

    if not definition.accepts(str(field.value)):
        reasons.append("does not match the expected format")
    if field.confidence < threshold:
        reasons.append(f"low confidence ({field.confidence:.2f})")
    match = _SOURCE.fullmatch(field.source.strip())
    if match is None or (match.group(1) and int(match.group(1)) > image_count):
        reasons.append("its source is not 'text' or an image in this email")
    return reasons


def _check_group(
    values: dict[str, FieldValue],
    definitions: tuple[FieldDef, ...],
    where: str,
    flags: list[str],
    *,
    image_count: int,
    threshold: float,
) -> dict[str, FieldValue]:
    by_name = {d.name: d for d in definitions}
    checked: dict[str, FieldValue] = {}
    for name, field in values.items():
        definition = by_name.get(name)
        if definition is None:
            flags.append(f"{where}: the unexpected field '{name}' was ignored")
            continue
        reasons = _check_field(field, definition, image_count=image_count, threshold=threshold)
        if reasons:
            field = _flag(field, reasons)
            flags.append(f"{where}, {name}: {'; '.join(reasons)}")
        checked[name] = field
    for definition in definitions:
        if definition.name not in checked and definition.required:
            checked[definition.name] = FieldValue(
                value=None,
                confidence=0.0,
                source="validation",
                flagged=True,
                note="A required value was not reported.",
            )
            flags.append(f"{where}, {definition.name}: required value is missing")
    return checked


def _value(*groups: dict[str, FieldValue], name: str) -> str | None:
    for group in groups:
        field = group.get(name)
        if field is not None and field.value is not None:
            return str(field.value)
    return None


def validate_extraction(
    extracted: ExtractedData,
    category: CategoryDefinition,
    *,
    image_count: int,
    email_text: str,
    threshold: float,
) -> tuple[ExtractedData, list[str]]:
    flags: list[str] = []
    options = {"image_count": image_count, "threshold": threshold}

    shared = _check_group(extracted.shared, category.shared_fields, "Shared", flags, **options)
    key = category.key_field
    records: list[dict[str, FieldValue]] = []
    first_seen: dict[str, int] = {}

    if not extracted.records:
        flags.append("No rows to change were found.")
    if len(extracted.records) > MAX_RECORDS:
        flags.append(f"More than {MAX_RECORDS} rows were reported; check this carefully.")

    for number, raw in enumerate(extracted.records, start=1):
        shown = _value(raw, name=key.name)
        where = f"Record {number}" + (f" ({shown})" if shown else "")
        record = _check_group(raw, category.record_fields, where, flags, **options)

        key_value = _value(record, name=key.name)
        if key_value is not None:
            if key_value in first_seen:
                reason = f"duplicate of record {first_seen[key_value]}"
                record[key.name] = _flag(record[key.name], [reason])
                flags.append(f"{where}: {reason}")
            else:
                first_seen[key_value] = number

        guards = category.guard_fields
        if guards and all(_value(record, name=g.name) is None for g in guards):
            names = ", ".join(g.name for g in guards)
            reason = f"none of {names} was found, so this row cannot be double-checked"
            if key.name in record:
                record[key.name] = _flag(record[key.name], [reason])
            flags.append(f"{where}: {reason}")

        rule = category.transitions
        if rule is not None:
            current, new = (
                _value(record, shared, name=rule.from_field),
                _value(shared, record, name=rule.to_field),
            )
            # A state missing from `allowed` has no allowed changes at all (for example WON)
            known = category.field(rule.from_field).values or ()
            if current in known and new is not None and new not in rule.allowed.get(current, ()):
                reason = f"changing {current} to {new} is not an allowed change"
                target = rule.from_field if rule.from_field in record else key.name
                if target in record:
                    record[target] = _flag(record[target], [reason])
                flags.append(f"{where}: {reason}")
        records.append(record)

    _cross_check_text(category, records, email_text, flags)
    return ExtractedData(shared=shared, records=records), list(dict.fromkeys(flags))


def _cross_check_text(
    category: CategoryDefinition,
    records: list[dict[str, FieldValue]],
    email_text: str,
    flags: list[str],
) -> None:
    """Things the email text says that the extraction does not match."""
    key = category.key_field
    pattern = re.compile(rf"(?<![A-Za-z0-9-])(?:{key.pattern})(?![A-Za-z0-9-])")
    extracted_keys = {v for r in records if (v := _value(r, name=key.name)) is not None}
    for found in dict.fromkeys(m.group(0) for m in pattern.finditer(email_text)):
        if found not in extracted_keys:
            flags.append(f"{key.name} {found} appears in the email text but was not extracted")

    text_amounts = set(_MONEY_IN_TEXT.findall(email_text))
    for definition in category.record_fields:
        if definition.type is not FieldType.MONEY:
            continue
        shown = {v for r in records if (v := _value(r, name=definition.name)) is not None}
        for amount in sorted(text_amounts - shown):
            flags.append(
                f"{definition.name} {amount} in the email text matches no extracted value "
                "(possible conflict between the text and the image)"
            )
            if len(records) == 1 and definition.name in records[0]:
                records[0][definition.name] = _flag(
                    records[0][definition.name], [f"the email text says {amount}"]
                )
