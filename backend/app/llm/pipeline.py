"""The AI steps in order: classify, extract, and clarify when needed.

The graph in Phase 5 calls this from its nodes. Evaluation calls it directly.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.categories.definition import UNKNOWN_CATEGORY, CategoryDefinition
from app.llm.clarify import draft_clarification
from app.llm.classify import classify
from app.llm.client import LLMClient
from app.llm.extract import extract
from app.llm.images import load_model_images
from app.llm.injection import injection_flags, is_injection_flag
from app.models.fields import Classification, ExtractedData
from app.models.llm import CallRecord, ClarificationDraft
from app.models.state import ParsedEmail

Outcome = Literal["ready_for_review", "needs_clarification"]


@dataclass
class AiResult:
    classification: Classification
    outcome: Outcome
    extracted: ExtractedData | None = None
    flags: list[str] = field(default_factory=list)
    clarification: ClarificationDraft | None = None
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def injection_suspected(self) -> bool:
        return any(is_injection_flag(flag) for flag in self.flags)


def _with_warnings(parsed: ParsedEmail, reported: list[str], flags: list[str]) -> list[str]:
    """Injection warnings go first, so a reviewer sees them before anything else."""
    text = f"{parsed.email.subject}\n{parsed.email.body_text}"
    return [*injection_flags(text, reported), *flags]


def run_ai_steps(
    client: LLMClient,
    parsed: ParsedEmail,
    run_dir: Path,
    categories: dict[str, CategoryDefinition],
    *,
    threshold: float,
    category_override: str | None = None,
) -> AiResult:
    image_blocks = load_model_images(run_dir, parsed.images)
    calls: list[CallRecord] = []

    classification, made = classify(
        client, parsed, image_blocks, categories, override=category_override
    )
    calls += made
    flags: list[str] = []
    reported = list(classification.ai_directed_text)
    if classification.category != UNKNOWN_CATEGORY and classification.confidence < threshold:
        flags.append(
            f"The request type is uncertain ({classification.confidence:.2f}): "
            f"{classification.explanation}"
        )

    if classification.category == UNKNOWN_CATEGORY:
        problems = ["The request does not match any supported correction type."]
        if classification.explanation:
            problems.append(f"What we understood: {classification.explanation}")
        # The warnings are for our reviewer: they are never passed into the reply to the sender
        draft, made = draft_clarification(client, parsed, problems)
        return AiResult(
            classification,
            "needs_clarification",
            None,
            _with_warnings(parsed, reported, problems),
            draft,
            [*calls, *made],
        )

    result = extract(
        client, parsed, image_blocks, categories[classification.category], threshold=threshold
    )
    calls += result.calls
    flags += result.flags
    reported += result.ai_directed_text
    outcome: Outcome = "ready_for_review" if result.extracted.records else "needs_clarification"
    draft = None
    if outcome == "needs_clarification":
        draft, made = draft_clarification(client, parsed, flags)
        calls += made
    return AiResult(
        classification,
        outcome,
        result.extracted,
        _with_warnings(parsed, reported, flags),
        draft,
        calls,
    )
