"""Draft a reply asking the sender for what is missing. Text only: no images are sent."""

from app.llm.client import LLMClient
from app.llm.messages import build_content, clarify_instruction, load_prompt
from app.llm.schemas import clarification_tool
from app.llm.structured import call_validated
from app.models.llm import CallRecord, ClarificationDraft
from app.models.state import ParsedEmail


def draft_clarification(
    client: LLMClient, parsed: ParsedEmail, problems: list[str]
) -> tuple[ClarificationDraft, list[CallRecord]]:
    text_only = parsed.model_copy(update={"images": []})
    return call_validated(
        client,
        purpose="clarify",
        system=load_prompt("system"),
        content=build_content(text_only, [], clarify_instruction(problems)),
        tool=clarification_tool(),
        build=lambda data: ClarificationDraft.model_validate(data),
    )
