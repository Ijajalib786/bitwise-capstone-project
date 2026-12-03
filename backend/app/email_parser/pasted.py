"""Pasted request: text typed or pasted into the UI, plus uploaded images. No headers."""

from collections.abc import Sequence

from app.email_parser.parts import Extracted, ImageCandidate


def read_pasted(text: str, images: Sequence[tuple[str, bytes]] = ()) -> Extracted:
    """`images` are (file name, bytes) pairs, in the order the user added them."""
    return Extracted(
        format="pasted",
        text=text,
        candidates=[ImageCandidate(data=data, name=name) for name, data in images],
    )
