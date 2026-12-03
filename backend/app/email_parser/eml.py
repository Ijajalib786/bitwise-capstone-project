"""Read a .eml file (a standard MIME email) with Python's own email package."""

from email import message_from_bytes, policy
from email.message import Message

from app.email_parser.errors import EmailParseError
from app.email_parser.limits import MAX_FORWARD_DEPTH
from app.email_parser.parts import Extracted, ImageCandidate
from app.email_parser.text import clean_name, html_to_text
from app.models.state import SkippedPart

_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")
_IDENTIFYING_HEADERS = ("from", "to", "subject", "date", "message-id", "content-type")


def _header(message: Message, name: str) -> str | None:
    try:
        value = message[name]
        return None if value is None else str(value)
    except Exception:  # a malformed header must not stop the whole email
        return None


def _decoded_text(part: Message) -> str:
    try:
        return part.get_content()
    except Exception:  # unknown charset or broken encoding: fall back to lossy decoding
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")


def _is_attachment(part: Message) -> bool:
    return (part.get_content_disposition() or "").lower() == "attachment"


def _looks_like_image(part: Message) -> bool:
    name = (part.get_filename() or "").lower()
    return part.get_content_maintype() == "image" or name.endswith(_IMAGE_EXTENSIONS)


class _Reader:
    def __init__(self, out: Extracted):
        self.out = out
        self.defects = 0

    def visit(self, part: Message, depth: int) -> str:
        """Return the text of this part and everything below it. Collects images on the way."""
        self.defects += len(getattr(part, "defects", []) or [])
        content_type = part.get_content_type()

        # Checked first: Python reports a forwarded message as "multipart" too
        if content_type == "message/rfc822":
            return self._forwarded(part, depth)
        if part.is_multipart():
            if content_type == "multipart/alternative":
                return self._alternative(part, depth)
            texts = [self.visit(child, depth) for child in part.iter_parts()]
            return "\n\n".join(text for text in texts if text.strip())

        if _looks_like_image(part):
            self._image(part)
            return ""
        if part.get_content_maintype() == "text" and not _is_attachment(part):
            return self._text(part, content_type)

        reason = (
            "text attachment is not read"
            if part.get_content_maintype() == "text"
            else ("not an image")
        )
        self.out.skipped.append(
            SkippedPart(
                kind="attachment",
                name=clean_name(part.get_filename() or content_type),
                reason=reason,
            )
        )
        return ""

    def _alternative(self, part: Message, depth: int) -> str:
        """The same content in several forms: prefer the plain-text one."""
        plain, other = "", ""
        for child in part.iter_parts():
            text = self.visit(child, depth)
            if child.get_content_type() == "text/plain":
                plain = plain or text
            elif text.strip():
                other = other or text
        return plain if plain.strip() else other

    def _text(self, part: Message, content_type: str) -> str:
        content = _decoded_text(part)
        if content_type == "text/html":
            text, cids = html_to_text(content)
            self.out.referenced_cids |= cids
            return text
        return content

    def _image(self, part: Message) -> None:
        data = part.get_payload(decode=True) or b""
        cid = (part["Content-ID"] or "").strip().strip("<>").lower() or None
        inline = (part.get_content_disposition() or "").lower() == "inline" or (
            cid is not None and not _is_attachment(part)
        )
        self.out.candidates.append(
            ImageCandidate(data=data, name=part.get_filename() or cid or "", inline=inline, cid=cid)
        )

    def _forwarded(self, part: Message, depth: int) -> str:
        if depth >= MAX_FORWARD_DEPTH:
            self.out.skipped.append(
                SkippedPart(kind="message", reason="forwarded messages are nested too deeply")
            )
            return ""
        payload = part.get_payload()
        inner = payload[0] if isinstance(payload, list) and payload else None
        if not isinstance(inner, Message):
            return ""
        text = self.visit(inner, depth + 1)
        return f"--- Forwarded message ---\n{text}\n--- End of forwarded message ---"


def read_eml(data: bytes) -> Extracted:
    if not data.strip():
        raise EmailParseError("The email is empty.")
    message = message_from_bytes(data, policy=policy.default)
    if not any(_header(message, name) for name in _IDENTIFYING_HEADERS):
        raise EmailParseError("This does not look like an email message.")

    out = Extracted(
        format="eml",
        subject=_header(message, "Subject") or "",
        sender=_header(message, "From") or "",
        received_at=_header(message, "Date"),
        message_id=_header(message, "Message-ID"),
    )
    reader = _Reader(out)
    out.text = reader.visit(message, depth=0)
    if reader.defects:
        out.warnings.append("The email has structural problems; some parts may be missing.")
    return out
