"""Entry points: an email file or pasted text in, a ParsedEmail out."""

from collections.abc import Sequence
from pathlib import Path

from app.email_parser.eml import read_eml
from app.email_parser.errors import EmailParseError
from app.email_parser.images import store_images
from app.email_parser.limits import MAX_EMAIL_BYTES, MAX_IMAGES, MAX_TEXT_CHARS
from app.email_parser.msg import read_msg
from app.email_parser.parts import Extracted
from app.email_parser.pasted import read_pasted
from app.email_parser.text import clean_body, clean_header
from app.models.state import EmailContent, ParsedEmail

OLE_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")  # every Outlook .msg file starts like this


def _finish(extracted: Extracted, run_dir: Path) -> ParsedEmail:
    text, truncated = clean_body(extracted.text)
    images, skipped = store_images(extracted.candidates, run_dir)

    warnings = list(extracted.warnings)
    if truncated:
        warnings.append(f"The text was cut at {MAX_TEXT_CHARS:,} characters.")
    if not text:
        warnings.append("No readable text was found.")
    if not images:
        warnings.append("No usable images were found.")
    if any(item.reason.startswith("limit of") for item in skipped):
        warnings.append(f"More than {MAX_IMAGES} images were sent; the extra ones were not used.")
    known = {c.cid for c in extracted.candidates if c.cid}
    if extracted.referenced_cids - known:
        warnings.append("The message refers to images that are not in the email.")

    return ParsedEmail(
        email=EmailContent(
            subject=clean_header(extracted.subject),
            sender=clean_header(extracted.sender),
            received_at=clean_header(extracted.received_at) or None,
            message_id=clean_header(extracted.message_id) or None,
            format=extracted.format,
            body_text=text,
        ),
        images=images,
        skipped=[*extracted.skipped, *skipped],
        warnings=warnings,
    )


def parse_email(data: bytes, run_dir: Path, filename: str | None = None) -> ParsedEmail:
    """Parse a .eml or .msg file. The format is decided by the file's bytes, not its name.

    Images are written under `run_dir/images`. Raises EmailParseError, and nothing else, when
    the input is unusable.
    """
    if len(data) > MAX_EMAIL_BYTES:
        raise EmailParseError(f"The file is larger than {MAX_EMAIL_BYTES // (1024 * 1024)} MB.")
    is_msg = data.startswith(OLE_SIGNATURE)
    if (filename or "").lower().endswith(".msg") and not is_msg:
        raise EmailParseError("The file is named .msg but is not an Outlook message.")

    try:
        extracted = read_msg(data) if is_msg else read_eml(data)
    except EmailParseError:
        raise
    except Exception as error:  # hostile input can fail inside the parsers in many ways
        raise EmailParseError("The email could not be read.") from error
    return _finish(extracted, run_dir)


def parse_pasted(text: str, images: Sequence[tuple[str, bytes]], run_dir: Path) -> ParsedEmail:
    """Parse text and uploaded images entered directly in the UI."""
    if not text.strip() and not images:
        raise EmailParseError("Nothing was submitted.")
    return _finish(read_pasted(text, images), run_dir)
