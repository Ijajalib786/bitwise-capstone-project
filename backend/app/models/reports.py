"""Check results, reviewer decisions and the final execution report.

`passed` is always computed from the evidence and never accepted as input, so a stored or
forged payload cannot claim success. Each report records the hash of the SQL it examined,
so a pass for one script cannot be reused for another.
"""

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

from app.models.fields import Classification, ExtractedData, NonBlankStr, ParamValue

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sql_digest(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


class CheckResult(BaseModel):
    rule: NonBlankStr
    passed: bool
    detail: str = ""


class StaticReport(BaseModel):
    sql_sha256: Sha256
    checks: list[CheckResult] = Field(default_factory=list)

    @computed_field
    @property
    def passed(self) -> bool:
        # No checks means nothing was verified
        return bool(self.checks) and all(check.passed for check in self.checks)


class SandboxReport(BaseModel):
    sql_sha256: Sha256
    expected_rows: int = Field(ge=0)
    actual_rows: int = Field(ge=0)
    before: list[dict[str, Any]] = Field(default_factory=list)
    after: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None

    @computed_field
    @property
    def passed(self) -> bool:
        # A change that expects to touch nothing is never a valid pass
        return (
            self.error is None
            and self.expected_rows > 0
            and (self.actual_rows == self.expected_rows)
        )


class DecisionType(str, Enum):
    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"
    CLARIFY = "clarify"


class FieldEdit(BaseModel):
    """One value changed by the reviewer. Records can be edited, not added or removed."""

    model_config = ConfigDict(extra="forbid")

    record: Annotated[int, Field(strict=True, ge=0)] | None  # 0-based; None = shared value
    field: NonBlankStr
    value: ParamValue


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: DecisionType
    reviewer: NonBlankStr
    reason: NonBlankStr | None = None
    note: NonBlankStr | None = None
    edits: list[FieldEdit] = Field(default_factory=list)
    timestamp: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _require_details(self) -> "ReviewDecision":
        if self.decision is DecisionType.REJECT and self.reason is None:
            raise ValueError("A rejection needs a reason")
        if self.decision is DecisionType.CLARIFY and self.note is None:
            raise ValueError("A clarification request needs a note")
        if self.decision is DecisionType.EDIT and not self.edits:
            raise ValueError("An edit needs at least one changed field")
        if self.decision is not DecisionType.EDIT and self.edits:
            # Otherwise edited values could be approved without being re-checked
            raise ValueError("Field edits are only allowed with the edit decision")
        targets = [(edit.record, edit.field) for edit in self.edits]
        if len(targets) != len(set(targets)):
            raise ValueError("The same field cannot be edited twice in one decision")
        return self


class ExecutionReport(BaseModel):
    """Audit record in the final package. Can only be built for an approved, checked script."""

    run_id: NonBlankStr
    email_ref: NonBlankStr
    classification: Classification
    extraction: ExtractedData
    # Kept exactly as checked: stripping it would change the SHA-256 the reports vouch for
    sql: Annotated[str, StringConstraints(min_length=1)]
    static_report: StaticReport
    sandbox_report: SandboxReport
    review: ReviewDecision
    generated_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _only_approved_and_checked(self) -> "ExecutionReport":
        if not self.sql.strip():
            raise ValueError("The script is empty")
        if self.review.decision is not DecisionType.APPROVE:
            raise ValueError("An execution report requires an approve decision")
        digest = sql_digest(self.sql)
        for report in (self.static_report, self.sandbox_report):
            if not report.passed or report.sql_sha256 != digest:
                raise ValueError("Checks must have passed for exactly this SQL")
        return self
