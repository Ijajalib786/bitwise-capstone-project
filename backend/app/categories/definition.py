"""Schema for category YAML files.

A definition decides which values may ever reach a SQL template, so it is validated
strictly: unknown keys are errors, and free text cannot be declared.
"""

import re
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.fields import NonBlankStr

UNKNOWN_CATEGORY = "unknown"  # handled in code; it has no definition file
MONEY_PATTERN = r"[0-9]{1,10}\.[0-9]{2}"

# The only tables any category may touch
SandboxTable = Literal[
    "ops.merchants",
    "ops.transactions",
    "ops.chargebacks",
    "ops.disputes",
    "ops.reserves",
    "ops.ach_returns",
]

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FieldType(str, Enum):
    STRING = "string"  # must declare a pattern
    ENUM = "enum"  # must list its values
    MONEY = "money"  # a string such as "249.99", never a float


class FieldRole(str, Enum):
    KEY = "key"  # identifies the row
    GUARD = "guard"  # must also match the row, to catch a misread key
    CHANGE = "change"  # new value being written


class FieldDef(_Strict):
    name: Name
    type: FieldType
    role: FieldRole
    column: Name
    required: bool = False
    description: str = Field(default="", max_length=300)  # shown to the model in its prompt
    pattern: NonBlankStr | None = None
    values: tuple[NonBlankStr, ...] | None = None

    @model_validator(mode="after")
    def _type_is_constrained(self) -> "FieldDef":
        if (self.type is FieldType.STRING) != (self.pattern is not None):
            raise ValueError(f"{self.name}: a pattern is required for strings, and only strings")
        if (self.type is FieldType.ENUM) != bool(self.values):
            raise ValueError(f"{self.name}: values are required for enums, and only enums")
        if self.pattern is not None:
            try:
                re.compile(self.pattern)
            except re.error as error:
                raise ValueError(f"{self.name}: invalid pattern: {error}") from error
        return self

    def accepts(self, value: object) -> bool:
        """True only if the whole value fits this field."""
        if not isinstance(value, str):
            return False
        if self.type is FieldType.ENUM:
            return value in self.values
        pattern = MONEY_PATTERN if self.type is FieldType.MONEY else self.pattern
        # fullmatch: "$" in a pattern would otherwise allow a trailing newline
        return re.fullmatch(pattern, value) is not None


class Transitions(_Strict):
    """Which current values may change to which new values."""

    from_field: Name
    to_field: Name
    allowed: dict[NonBlankStr, tuple[NonBlankStr, ...]]


class CategoryDefinition(_Strict):
    name: Name
    title: NonBlankStr
    description: NonBlankStr
    template: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*\.sql\.j2$")]
    approved_tables: tuple[SandboxTable, ...] = Field(min_length=1)
    # The one table the UPDATE statements change, and columns set to now() on every change
    target_table: SandboxTable
    touch_columns: tuple[Name, ...] = ()
    record_fields: tuple[FieldDef, ...] = Field(min_length=1)
    shared_fields: tuple[FieldDef, ...] = ()
    transitions: Transitions | None = None
    # A named rule, so nothing from a YAML file is ever evaluated
    expected_rows: Literal["record_count"]

    def field(self, name: str) -> FieldDef:
        for candidate in (*self.record_fields, *self.shared_fields):
            if candidate.name == name:
                return candidate
        raise KeyError(name)

    @property
    def key_field(self) -> FieldDef:
        return next(f for f in self.record_fields if f.role is FieldRole.KEY)

    @property
    def guard_fields(self) -> tuple[FieldDef, ...]:
        return tuple(f for f in self.record_fields if f.role is FieldRole.GUARD)

    @property
    def change_fields(self) -> tuple[FieldDef, ...]:
        """Fields whose values are written, shared ones first (the order of the SET clause)."""
        return tuple(
            f for f in (*self.shared_fields, *self.record_fields) if f.role is FieldRole.CHANGE
        )

    @property
    def update_columns(self) -> tuple[str, ...]:
        """The only columns an UPDATE may set."""
        return (*dict.fromkeys(f.column for f in self.change_fields), *self.touch_columns)

    @model_validator(mode="after")
    def _consistent(self) -> "CategoryDefinition":
        if self.name == UNKNOWN_CATEGORY:
            raise ValueError("'unknown' is reserved and cannot be defined")
        if self.target_table not in self.approved_tables:
            raise ValueError("target_table must be one of approved_tables")
        if len(self.touch_columns) != len(set(self.touch_columns)):
            raise ValueError("touch_columns must be unique")
        if set(self.touch_columns) & {f.column for f in (*self.record_fields, *self.shared_fields)}:
            raise ValueError("A touch column cannot also be the column of a field")
        if not any(f.role is FieldRole.CHANGE for f in (*self.record_fields, *self.shared_fields)):
            raise ValueError("A category needs at least one change field")

        every_field = (*self.record_fields, *self.shared_fields)
        names = [f.name for f in every_field]
        if len(names) != len(set(names)):
            raise ValueError("Field names must be unique")

        keys = [f for f in every_field if f.role is FieldRole.KEY]
        if len(keys) != 1 or keys[0] not in self.record_fields or not keys[0].required:
            raise ValueError("Exactly one required key field is needed, in record_fields")
        if any(f.role is FieldRole.GUARD for f in self.shared_fields):
            raise ValueError("Guard fields belong in record_fields")

        if self.transitions is not None:
            try:
                source = self.field(self.transitions.from_field)
                target = self.field(self.transitions.to_field)
            except KeyError as error:
                raise ValueError(f"Transitions refer to unknown field {error}") from error
            if source.type is not FieldType.ENUM or target.type is not FieldType.ENUM:
                raise ValueError("Transitions need enum fields")
            for old, new_values in self.transitions.allowed.items():
                if old not in source.values or not set(new_values) <= set(target.values):
                    raise ValueError(f"Transition from {old} uses a value that is not declared")
        return self
