"""Build the prompts and the user message sent to Claude.

The sender's text goes between <email_data> tags and is labelled as outside data. The task
instruction comes after it, outside the tags. The sender cannot close the tag early: any tag
that looks like ours is removed from their text first.
"""

import re
from pathlib import Path
from typing import Any

from app.categories.definition import CategoryDefinition
from app.llm.schemas import describe_field
from app.models.state import ParsedEmail

PROMPTS_DIR = Path(__file__).parent / "prompts"
_OUR_TAG = re.compile(r"<\s*/?\s*email_data\b[^>]*>?", re.IGNORECASE)


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def _fill(template: str, **values: str) -> str:
    for key, value in values.items():
        template = template.replace(f"<<{key.upper()}>>", value)
    return template


def neutralise(text: str) -> str:
    return _OUR_TAG.sub("[tag removed]", text)


def classify_instruction(categories: dict[str, CategoryDefinition]) -> str:
    listing = "\n".join(
        f"- {name}: {' '.join(category.description.split())}"
        for name, category in categories.items()
    )
    return _fill(load_prompt("classify"), categories=listing)


def extract_instruction(category: CategoryDefinition) -> str:
    def fields(group) -> str:
        return "\n".join(
            f"- {f.name}{' (required)' if f.required else ''}: {describe_field(f)}" for f in group
        )

    return _fill(
        load_prompt("extract"),
        title=category.title,
        description=" ".join(category.description.split()),
        shared_fields=fields(category.shared_fields) or "- (none)",
        record_fields=fields(category.record_fields),
    )


def clarify_instruction(problems: list[str]) -> str:
    listing = "\n".join(f"- {problem}" for problem in problems) or "- (not specified)"
    return _fill(load_prompt("clarify"), problems=listing)


def email_block(parsed: ParsedEmail) -> str:
    email = parsed.email
    lines = [
        "<email_data>",
        f"Subject: {neutralise(email.subject)}",
        f"From: {neutralise(email.sender)}",
        f"Date: {neutralise(email.received_at or '')}",
        "Text:",
        neutralise(email.body_text) or "(no text)",
        "</email_data>",
    ]
    return "\n".join(lines)


def build_content(
    parsed: ParsedEmail, image_blocks: list[dict[str, Any]], instruction: str
) -> list[dict[str, Any]]:
    """Email text, then each image preceded by its label, then the task."""
    if len(image_blocks) != len(parsed.images):
        raise ValueError("Each image needs exactly one image block.")
    content: list[dict[str, Any]] = [{"type": "text", "text": email_block(parsed)}]
    if image_blocks:
        content.append({"type": "text", "text": f"The email has {len(image_blocks)} image(s):"})
    for ref, block in zip(parsed.images, image_blocks, strict=True):
        placement = "shown in the message body" if ref.inline else "attached"
        content.append({"type": "text", "text": f"Image {ref.index} ({placement}):"})
        content.append(block)
    content.append({"type": "text", "text": instruction})
    return content
