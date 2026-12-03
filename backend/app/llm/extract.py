"""Step 2: read the values out of the email and its images."""

from dataclasses import dataclass, field
from typing import Any

from app.categories.definition import CategoryDefinition
from app.llm.client import LLMClient
from app.llm.messages import build_content, extract_instruction, load_prompt
from app.llm.schemas import extraction_tool
from app.llm.structured import call_validated
from app.llm.validation import validate_extraction
from app.models.fields import ExtractedData, FieldValue
from app.models.llm import CallRecord
from app.models.state import ParsedEmail


@dataclass
class ExtractionResult:
    extracted: ExtractedData
    flags: list[str]
    calls: list[CallRecord] = field(default_factory=list)
    ai_directed_text: list[str] = field(default_factory=list)  # reported by the model


def _entry(raw: Any) -> FieldValue:
    if not isinstance(raw, dict):
        raise ValueError("each field must be an object with value, confidence and source")
    entry = dict(raw)
    entry.pop("flagged", None)  # only our own checks decide what is flagged, never the model
    value = entry.get("value")
    if isinstance(value, str):
        entry["value"] = value.strip() or None  # an empty string means "nothing found"
    if not entry.get("note"):
        entry.pop("note", None)
    return FieldValue.model_validate(entry)


def parse_extraction(data: dict[str, Any]) -> ExtractedData:
    """Claude's tool input as our model. Raises ValueError (or a Pydantic error) if malformed."""
    shared, records = data.get("shared"), data.get("records")
    if not isinstance(shared, dict) or not isinstance(records, list):
        raise ValueError("expected 'shared' (an object) and 'records' (a list)")
    if not all(isinstance(record, dict) for record in records):
        raise ValueError("every record must be an object")
    return ExtractedData(
        shared={name: _entry(raw) for name, raw in shared.items()},
        records=[{name: _entry(raw) for name, raw in record.items()} for record in records],
    )


def reported_text(data: dict[str, Any]) -> list[str]:
    """The model's list of text aimed at an AI. Lenient: it is only ever shown, never acted on."""
    reported = data.get("ai_directed_text") or []
    if isinstance(reported, str):
        reported = [reported]
    if not isinstance(reported, list):
        raise ValueError("ai_directed_text must be a list of strings")
    return [item for item in reported if isinstance(item, str)]


def extract(
    client: LLMClient,
    parsed: ParsedEmail,
    image_blocks: list[dict[str, Any]],
    category: CategoryDefinition,
    *,
    threshold: float,
) -> ExtractionResult:
    (extracted, reported), calls = call_validated(
        client,
        purpose="extract",
        system=load_prompt("system"),
        content=build_content(parsed, image_blocks, extract_instruction(category)),
        tool=extraction_tool(category),
        build=lambda data: (parse_extraction(data), reported_text(data)),
    )
    checked, flags = validate_extraction(
        extracted,
        category,
        image_count=len(parsed.images),
        email_text=parsed.email.body_text,
        threshold=threshold,
    )
    return ExtractionResult(extracted=checked, flags=flags, calls=calls, ai_directed_text=reported)
