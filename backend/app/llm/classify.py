"""Step 1: which kind of request is this?"""

from typing import Any

from app.categories.definition import UNKNOWN_CATEGORY, CategoryDefinition
from app.llm.client import LLMClient
from app.llm.messages import build_content, classify_instruction, load_prompt
from app.llm.schemas import classification_tool
from app.llm.structured import call_validated
from app.models.fields import Classification
from app.models.llm import CallRecord
from app.models.state import ParsedEmail


def classify(
    client: LLMClient,
    parsed: ParsedEmail,
    image_blocks: list[dict[str, Any]],
    categories: dict[str, CategoryDefinition],
    *,
    override: str | None = None,
) -> tuple[Classification, list[CallRecord]]:
    """A category chosen by the user skips Claude entirely."""
    allowed = {*categories, UNKNOWN_CATEGORY}
    if override is not None:
        if override not in allowed:
            raise ValueError(f"Unknown category: {override}")
        return Classification(
            category=override, confidence=1.0, explanation="Chosen by the user."
        ), []

    def build(data: dict[str, Any]) -> Classification:
        result = Classification.model_validate(data)
        if result.category not in allowed:
            raise ValueError("the category is not one of the allowed categories")
        return result

    return call_validated(
        client,
        purpose="classify",
        system=load_prompt("system"),
        content=build_content(parsed, image_blocks, classify_instruction(categories)),
        tool=classification_tool(categories),
        build=build,
    )
