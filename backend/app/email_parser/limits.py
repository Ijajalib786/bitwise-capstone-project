"""Limits for untrusted input. Anything over a limit is skipped and reported, never ignored."""

MAX_EMAIL_BYTES = 25 * 1024 * 1024
MAX_IMAGES = 10
MAX_IMAGE_BYTES = 10 * 1024 * 1024
# Checked from the file header before the image is decoded, to stop decompression bombs
MAX_IMAGE_PIXELS = 40_000_000
MAX_TEXT_CHARS = 100_000
MAX_HEADER_CHARS = 500
MAX_NAME_CHARS = 100
MAX_FORWARD_DEPTH = 2  # forwarded messages inside forwarded messages
ALLOWED_IMAGE_FORMATS = frozenset({"PNG", "JPEG"})
