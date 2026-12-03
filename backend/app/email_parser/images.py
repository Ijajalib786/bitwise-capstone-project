"""Check every image from an email and store the safe ones.

An image from an email is untrusted. Its declared type and file name are ignored: the real
format comes from the bytes. Only PNG and JPEG pass. Each is decoded and saved again as a
plain PNG, which drops metadata (camera, GPS) and flattens transparency, so nothing hides in
the file. Files are named by a counter, never by anything the email says.
"""

import hashlib
import io
import warnings
from pathlib import Path

from PIL import Image, ImageOps

from app.email_parser.limits import (
    ALLOWED_IMAGE_FORMATS,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
    MAX_IMAGES,
)
from app.email_parser.parts import ImageCandidate
from app.email_parser.text import clean_name
from app.models.state import ImageRef, SkippedPart

IMAGES_DIR = "images"


def _normalise(data: bytes) -> tuple[bytes, int, int]:
    """Verify one image and return it as plain PNG bytes with its size.

    Raises ValueError with a reason that is safe to show the reviewer.
    """
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    if not data:
        raise ValueError("empty")
    try:
        with warnings.catch_warnings():
            # A decompression-bomb warning is treated as an error
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            detected = image.format
            if detected not in ALLOWED_IMAGE_FORMATS:
                raise ValueError(f"not a PNG or JPEG image (found {detected})")
            width, height = image.size
            if width * height > MAX_IMAGE_PIXELS:
                raise ValueError(f"too many pixels ({width} x {height})")
            if getattr(image, "n_frames", 1) > 1:
                raise ValueError("animated or multi-frame image")
            image.load()
    except ValueError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        # Pillow's own guard fired before ours did
        raise ValueError("too many pixels") from error
    except Exception as error:  # hostile input can fail in many ways inside the decoder
        raise ValueError("not a readable PNG or JPEG image") from error

    image = ImageOps.exif_transpose(image)  # honour a phone's rotation before metadata is dropped
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")  # transparent areas become white
        flat.paste(rgba, mask=rgba.getchannel("A"))
    else:
        flat = image.convert("RGB")

    out = io.BytesIO()
    flat.save(out, format="PNG")  # a new image: no metadata is carried over
    png = out.getvalue()
    if len(png) > MAX_IMAGE_BYTES:
        raise ValueError(f"larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB after conversion")
    return png, flat.width, flat.height


def store_images(
    candidates: list[ImageCandidate], run_dir: Path
) -> tuple[list[ImageRef], list[SkippedPart]]:
    """Validate candidates in message order and write the good ones under run_dir/images."""
    refs: list[ImageRef] = []
    skipped: list[SkippedPart] = []
    seen: set[str] = set()
    folder = run_dir / IMAGES_DIR

    for candidate in candidates:
        name = clean_name(candidate.name) or "image"
        try:
            png, width, height = _normalise(candidate.data)
        except ValueError as problem:
            skipped.append(SkippedPart(kind="image", name=name, reason=str(problem)))
            continue

        digest = hashlib.sha256(png).hexdigest()
        if digest in seen:
            skipped.append(
                SkippedPart(kind="image", name=name, reason="duplicate of an image above")
            )
            continue
        if len(refs) >= MAX_IMAGES:
            skipped.append(
                SkippedPart(kind="image", name=name, reason=f"limit of {MAX_IMAGES} images reached")
            )
            continue
        seen.add(digest)

        index = len(refs) + 1
        filename = f"{index:03d}.png"
        target = folder / filename
        folder.mkdir(parents=True, exist_ok=True)
        if folder.resolve() not in target.resolve().parents:  # cannot happen; checked anyway
            raise RuntimeError("image path left the run folder")
        target.write_bytes(png)

        refs.append(
            ImageRef(
                index=index,
                filename=filename,
                path=f"{IMAGES_DIR}/{filename}",
                inline=candidate.inline,
                display_name=name,
                sha256=digest,
                width=width,
                height=height,
                size_bytes=len(png),
            )
        )
    return refs, skipped
