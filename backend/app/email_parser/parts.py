"""What a reader (eml, msg, pasted) hands to the shared finishing step."""

from dataclasses import dataclass, field
from typing import Literal

from app.models.state import SkippedPart


@dataclass
class ImageCandidate:
    """An image as found in the email. Not trusted until images.py has checked it."""

    data: bytes
    name: str = ""
    inline: bool = False
    cid: str | None = None


@dataclass
class Extracted:
    format: Literal["eml", "msg", "pasted"]
    subject: str = ""
    sender: str = ""
    received_at: str | None = None
    message_id: str | None = None
    text: str = ""
    candidates: list[ImageCandidate] = field(default_factory=list)
    referenced_cids: set[str] = field(default_factory=set)  # cid: links found in HTML
    skipped: list[SkippedPart] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
