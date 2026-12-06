"""Typed state that flows through the LangGraph nodes."""

from enum import Enum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.models.fields import Classification, ExtractedData, NonBlankStr
from app.models.llm import CallRecord, ClarificationDraft
from app.models.reports import (
    ReviewDecision,
    SandboxReport,
    StaticReport,
    sql_digest,
    utc_now,
)


class RunStatus(str, Enum):
    RECEIVED = "received"
    PROCESSING = "processing"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLARIFICATION_SENT = "clarification_sent"
    FAILED = "failed"


class EmailContent(BaseModel):
    """Text and headers of a request. Everything here is untrusted data."""

    subject: str = ""
    sender: str = ""
    received_at: str | None = None  # Date as written in the email; absent for pasted content
    message_id: str | None = None
    format: Literal["eml", "msg", "pasted"] = "pasted"
    body_text: str = ""


class ImageRef(BaseModel):
    """A verified image. The bytes live on disk; only this reference is checkpointed."""

    index: int = Field(ge=1)  # 1-based, in message order: the "image:N" used as a source
    filename: str  # generated ("001.png"), never taken from the email
    path: str  # relative to the run folder, e.g. "images/001.png"
    content_type: str = "image/png"  # everything is stored as PNG
    inline: bool = False  # shown inside the message body, rather than just attached
    display_name: str = ""  # the sender's file name, cleaned. For display only, never a path
    sha256: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    size_bytes: int = Field(ge=1)


class SkippedPart(BaseModel):
    """Something in the email that was not used, with a reason a reviewer can read."""

    kind: Literal["image", "attachment", "message", "text"]
    name: str = ""
    reason: str


class ParsedEmail(BaseModel):
    """What the parser hands to the rest of the agent."""

    email: EmailContent
    images: list[ImageRef] = Field(default_factory=list)
    skipped: list[SkippedPart] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RunEvent(BaseModel):
    node: str
    message: str
    level: str = "info"
    timestamp: AwareDatetime = Field(default_factory=utc_now)


class RequestState(BaseModel):
    run_id: NonBlankStr
    status: RunStatus = RunStatus.RECEIVED
    email: EmailContent | None = None
    images: list[ImageRef] = Field(default_factory=list)
    # How the request arrived. The input itself is kept in the run folder, never in the state.
    source_kind: Literal["file", "pasted"] | None = None
    source_name: str | None = None  # the uploaded file's name, for display only
    skipped: list[SkippedPart] = Field(default_factory=list)
    parse_warnings: list[str] = Field(default_factory=list)
    category_override: str | None = None
    classification: Classification | None = None
    extraction: ExtractedData = Field(default_factory=ExtractedData)
    reported_text: list[str] = Field(
        default_factory=list
    )  # text aimed at an AI, as the model saw it
    validation_flags: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)  # warnings first, then validation flags
    edited_fields: list[tuple[int | None, str]] = Field(default_factory=list)  # (record, field)
    edit_count: int = 0
    build_problems: list[str] = Field(default_factory=list)
    sql: str | None = None
    static_report: StaticReport | None = None
    sandbox_report: SandboxReport | None = None
    review: ReviewDecision | None = None
    clarification_draft: ClarificationDraft | None = None
    package_path: str | None = None  # relative to the run folder
    error: str | None = None
    events: list[RunEvent] = Field(default_factory=list)
    llm_calls: list[CallRecord] = Field(default_factory=list)

    @property
    def can_approve(self) -> bool:
        """The single approval rule, shared by the API and the graph."""
        if not self.sql or self.static_report is None or self.sandbox_report is None:
            return False
        digest = sql_digest(self.sql)
        return all(
            report.passed and report.sql_sha256 == digest
            for report in (self.static_report, self.sandbox_report)
        )
