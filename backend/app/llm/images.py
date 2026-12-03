"""Prepare the parser's verified PNG images for Claude.

The originals in the run folder stay untouched (the reviewer sees those). Only what is sent is
shrunk, and only when it must be: larger images are scaled down by the API anyway.
"""

import base64
import io
from pathlib import Path
from typing import Any

from PIL import Image

from app.models.state import ImageRef

MAX_EDGE = 1568  # pixels on the longest side
MAX_ENCODED_BYTES = 5_000_000  # the API limit per image, measured after base64


def _fit(data: bytes) -> bytes:
    image = Image.open(io.BytesIO(data))
    image.load()
    scale = min(1.0, MAX_EDGE / max(image.size))
    for _ in range(8):
        if scale == 1.0:
            candidate = data
        else:
            size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
            buffer = io.BytesIO()
            image.resize(size, Image.Resampling.LANCZOS).save(buffer, format="PNG")
            candidate = buffer.getvalue()
        if len(candidate) * 4 / 3 <= MAX_ENCODED_BYTES:
            return candidate
        scale *= 0.75
    raise ValueError("The image is too large to send.")


def load_model_images(run_dir: Path, refs: list[ImageRef]) -> list[dict[str, Any]]:
    """One image block per image, in message order."""
    root = run_dir.resolve()
    blocks = []
    for ref in refs:
        path = (root / ref.path).resolve()
        if root not in path.parents:  # a path from the parser can never point outside the run
            raise ValueError("Image path is outside the run folder.")
        data = _fit(path.read_bytes())
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.b64encode(data).decode("ascii"),
                },
            }
        )
    return blocks
