"""Read an Outlook .msg file with extract-msg.

What real Outlook files do, which this reader copes with:
- the body is often HTML only, and the plain-text body is empty
- text properties end with a NUL character
- the image is a normal attachment that the HTML points to with a cid: link
"""

import io
from email.utils import format_datetime

import extract_msg
from extract_msg.attachments import Attachment, EmbeddedMsgAttachment

from app.email_parser.errors import EmailParseError
from app.email_parser.limits import MAX_FORWARD_DEPTH
from app.email_parser.parts import Extracted, ImageCandidate
from app.email_parser.text import clean_name, html_to_text
from app.models.state import SkippedPart

_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg")


def _s(value: object) -> str:
    """Text property as a string, without the trailing NUL Outlook leaves on it."""
    return "" if value is None else str(value).replace("\x00", "").strip()


def _decode_html(raw: bytes | str) -> str:
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _read_message(message: extract_msg.Message, out: Extracted, depth: int) -> str:
    """Text of one message; its attachments are added to `out`."""
    plain = _s(getattr(message, "body", None))
    html_text = ""
    html = getattr(message, "htmlBody", None)
    if html:
        html_text, cids = html_to_text(_decode_html(html))
        out.referenced_cids |= cids

    if plain:
        text = plain
    else:
        text = html_text
        if not html_text.strip() and getattr(message, "rtfBody", None):
            out.warnings.append("The message body is RTF only, which is not supported yet.")

    for attachment in message.attachments:
        if isinstance(attachment, EmbeddedMsgAttachment):
            if depth >= MAX_FORWARD_DEPTH or not isinstance(attachment.data, extract_msg.MSGFile):
                out.skipped.append(
                    SkippedPart(kind="message", reason="forwarded messages are nested too deeply")
                )
                continue
            inner = _read_message(attachment.data, out, depth + 1)
            text += f"\n\n--- Forwarded message ---\n{inner}\n--- End of forwarded message ---"
        elif isinstance(attachment, Attachment) and isinstance(attachment.data, bytes | bytearray):
            _add_attachment(attachment, out)
        else:
            out.skipped.append(SkippedPart(kind="attachment", reason="unsupported attachment type"))
    return text


def _add_attachment(attachment: Attachment, out: Extracted) -> None:
    name = _s(attachment.longFilename or attachment.shortFilename or attachment.name)
    mime = _s(attachment.mimetype).lower()
    cid = _s(attachment.cid).strip("<>").lower() or None
    if mime.startswith("image/") or name.lower().endswith(_IMAGE_EXTENSIONS):
        out.candidates.append(
            ImageCandidate(
                data=bytes(attachment.data),
                name=name or cid or "",
                inline=bool(cid and cid in out.referenced_cids),
                cid=cid,
            )
        )
    else:
        out.skipped.append(
            SkippedPart(kind="attachment", name=clean_name(name), reason="not an image")
        )


def read_msg(data: bytes) -> Extracted:
    try:
        message = extract_msg.Message(io.BytesIO(data))
    except Exception as error:  # not a message (for example an appointment) or a damaged file
        raise EmailParseError("The Outlook file is not a readable email message.") from error

    with message:
        sender = _s(message.sender)
        if "@" not in sender:  # internal Exchange senders may only have a directory path here
            sender = _s(getattr(message, "senderEmail", None)) or sender
        date = getattr(message, "date", None)
        out = Extracted(
            format="msg",
            subject=_s(message.subject),
            sender=sender,
            received_at=format_datetime(date) if date else None,
            message_id=_s(getattr(message, "messageId", None)) or None,
        )
        out.text = _read_message(message, out, depth=0)
    return out
