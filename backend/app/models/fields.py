"""Values produced by the LLM (or edited by a reviewer). Untrusted until validated."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, StringConstraints

NonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]

# No floats: money amounts stay as strings and are parsed with Decimal during validation.
# No lists: several values mean several records, each with its own confidence and source.
ParamValue = StrictStr | StrictInt


class FieldValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: ParamValue | None  # None means unreadable or missing
    confidence: Confidence
    source: NonBlankStr  # e.g. "image:2", "text:L14-16", "reviewer"
    flagged: bool = False  # below threshold, conflicting or unreadable
    note: str | None = None


FieldMap = dict[NonBlankStr, FieldValue]
Record = Annotated[FieldMap, Field(min_length=1)]


class ExtractedData(BaseModel):
    """Everything extracted from one request."""

    model_config = ConfigDict(extra="forbid")

    shared: FieldMap = Field(default_factory=dict)  # applies to every record, e.g. new_status
    records: list[Record] = Field(default_factory=list)  # one per database row to change


class Classification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: NonBlankStr  # includes "unknown"
    confidence: Confidence
    explanation: str
    # Text in the email or images that tries to instruct an AI, as reported by the model
    ai_directed_text: list[str] = Field(default_factory=list)
