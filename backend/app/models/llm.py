"""Records of calls to the language model, and what it drafts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.fields import NonBlankStr

CallPurpose = Literal["classify", "extract", "clarify"]


class CallRecord(BaseModel):
    """One call to Claude: enough to audit it and, in Phase 6, to send to Langfuse."""

    purpose: CallPurpose
    model: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    request_id: str | None = None
    attempts: int = Field(default=1, ge=1)  # HTTP attempts, counting automatic retries


class ClarificationDraft(BaseModel):
    """A plain-text email asking the sender for what is missing. Never executed."""

    model_config = ConfigDict(extra="forbid")

    subject: NonBlankStr = Field(max_length=150)
    body: NonBlankStr = Field(max_length=2000)
