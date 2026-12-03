"""Turn email text and headers into clean, safe-to-display text."""

import re
import unicodedata
from html.parser import HTMLParser

from app.email_parser.limits import MAX_HEADER_CHARS, MAX_NAME_CHARS, MAX_TEXT_CHARS

# Characters a human reviewer cannot see but a model can read. Removing them stops text from
# being hidden in plain sight: zero-width and bidirectional controls, the "tag" characters
# (invisible ASCII), the byte-order mark, and other control characters.
_REMOVED_CATEGORIES = {"Cc", "Cf", "Cs"}
_LINE_BREAKS = {" ", " "}


def _clean_chars(text: str) -> str:
    out = []
    for char in text:
        if char in "\n\t":
            out.append(char)
        elif char in _LINE_BREAKS:
            out.append("\n")
        elif unicodedata.category(char) not in _REMOVED_CATEGORIES:
            out.append(" " if unicodedata.category(char) == "Zs" else char)
    return "".join(out)


def clean_body(text: str) -> tuple[str, bool]:
    """Clean message text. Returns the text and whether it was cut at the length limit."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Cut early so a huge input is not scanned character by character
    text = _clean_chars(text[: MAX_TEXT_CHARS * 2])
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    truncated = len(text) > MAX_TEXT_CHARS
    return text[:MAX_TEXT_CHARS], truncated


def clean_header(value: object, limit: int = MAX_HEADER_CHARS) -> str:
    """A single line: no control characters, no line breaks, capped in length."""
    text = _clean_chars(str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def clean_name(value: object) -> str:
    """A file name for display only. Directory parts are dropped; it is never used as a path."""
    name = re.split(r"[\\/]", clean_header(value, limit=1000))[-1].strip(". ")
    return name[:MAX_NAME_CHARS]


# --- HTML to visible text ---------------------------------------------------------------

_VOID = set("br hr img input meta link area base col embed source track wbr".split())
_NEVER_SHOWN = set("script style head template noscript title svg".split())
_BLOCKS = set(
    "p div br hr tr li ul ol table blockquote pre section article header footer "
    "h1 h2 h3 h4 h5 h6".split()
)
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all"
    r"|font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|!|$)|opacity\s*:\s*0(?:\.0+)?\s*(?:;|!|$)",
    re.I,
)
_CID_LINK = re.compile(r"cid:([^\"'\s>)]+)", re.I)


def _is_hidden(attrs: dict[str, str | None]) -> bool:
    return (
        "hidden" in attrs
        or (attrs.get("aria-hidden") or "").lower() == "true"
        or bool(_HIDDEN_STYLE.search(attrs.get("style") or ""))
    )


class _VisibleText(HTMLParser):
    """Collects only text a person would see: no scripts, styles or hidden elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.cids: set[str] = set()
        self._stack: list[tuple[str, bool]] = []
        self._hidden = 0

    def _pop_to(self, index: int) -> None:
        while len(self._stack) > index:
            _, hidden = self._stack.pop()
            self._hidden -= int(hidden)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        if tag == "img":
            self.cids |= {m.lower() for m in _CID_LINK.findall(attributes.get("src") or "")}
        if tag == "body":
            # A <head> that was never closed must not hide the whole message
            for index, (name, _) in enumerate(self._stack):
                if name in {"head", "title"}:
                    self._pop_to(index)
                    break
        if tag in _VOID:
            if tag in _BLOCKS:
                self.parts.append("\n")
            return
        hidden = tag in _NEVER_SHOWN or _is_hidden(attributes)
        self._stack.append((tag, hidden))
        self._hidden += int(hidden)
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _VOID:
            self.handle_starttag(tag, attrs)  # self-closing elements hold no text

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                self._pop_to(index)
                break
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, set[str]]:
    """Visible text of an HTML body, and the cid: image links it contains."""
    parser = _VisibleText()
    parser.feed(html)
    parser.close()
    return "".join(parser.parts), parser.cids
