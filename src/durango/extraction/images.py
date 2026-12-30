"""Prepare an uploaded image for Claude: open it safely, fix rotation, shrink, encode.

Why not send the raw bytes? Phone photos are often 12+ MP and sideways (the
rotation is only a flag in the EXIF metadata). Claude downscales anything above its
limits anyway, so we send exactly the size it would use: fewer bytes and tokens,
the same result, and we stay under the API's per-image size limit.
"""

import base64
import io
import math
import warnings
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError

# Pillow can decode many formats; only allow the ones uploads accept (smaller attack
# surface: a file named .png can't make us run, say, an obscure TIFF decoder)
ALLOWED_FORMATS = ("PNG", "JPEG", "WEBP")
# Claude counts image cost in 28x28 px patches ("visual tokens")
PATCH_PX = 28
JPEG_QUALITY = 90
# The API's per-image limit is 10 MB base64 on the Claude API and 5 MB on Amazon
# Bedrock; stay under the smaller one so switching platforms can't break uploads
MAX_ENCODED_BYTES = 5 * 1024 * 1024


class ImageRejectedError(ValueError):
    """The file can't be used: not a supported image, corrupt, or far too large.

    Permanent: retrying the same bytes will fail the same way.
    """


@dataclass(frozen=True)
class PreparedImage:
    media_type: Literal["image/jpeg", "image/png"]
    data_base64: str
    width: int
    height: int


def _fits(width: int, height: int, max_edge: int, max_tokens: int) -> bool:
    return (
        math.ceil(width / PATCH_PX) * PATCH_PX <= max_edge
        and math.ceil(height / PATCH_PX) * PATCH_PX <= max_edge
        and math.ceil(width / PATCH_PX) * math.ceil(height / PATCH_PX) <= max_tokens
    )


def target_size(
    width: int, height: int, max_edge: int, max_tokens: int
) -> tuple[int, int]:
    """The largest aspect-preserving size within Claude's edge AND token limits.

    For most photos the token limit decides, not the edge: scaling a 4000x3000
    photo to a 2576 px long edge would still be over the token budget.
    Binary search on the width (the rule from the Claude vision docs).
    """
    if _fits(width, height, max_edge, max_tokens):
        return width, height
    if height > width:
        h, w = target_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width  # lo always fits, hi never does
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if _fits(mid, max(round(mid / aspect), 1), max_edge, max_tokens):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def prepare_image(
    data: bytes, *, max_pixels: int, max_edge: int, max_tokens: int
) -> PreparedImage:
    """Decode, orient, downscale and re-encode an image as base64 JPEG/PNG."""
    try:
        # Turn Pillow's "this might be a decompression bomb" warning into an error
        # (a small file that claims e.g. 50k x 50k px would eat all our memory)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img: Image.Image = Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS)
            # open() only reads the header; check the declared size before decoding
            if img.width * img.height > max_pixels:
                raise ImageRejectedError(
                    f"Image is too large to process ({img.width}x{img.height} px)"
                )
            img.load()
            source_format = img.format  # resize/transpose return copies without it
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as err:
        raise ImageRejectedError("Image is too large to process") from err
    except (UnidentifiedImageError, OSError) as err:
        # UnidentifiedImageError: not an allowed format; OSError: truncated/corrupt
        raise ImageRejectedError("File is not a readable PNG, JPEG or WebP") from err

    # Phones store "rotate 90°" as an EXIF tag instead of rotating the pixels;
    # apply it so Claude sees the form the right way up
    img = ImageOps.exif_transpose(img)

    width, height = target_size(img.width, img.height, max_edge, max_tokens)
    if (width, height) != img.size:
        # LANCZOS: the sharpest standard downscale filter, which matters for small text
        img = img.resize((width, height), Image.Resampling.LANCZOS)

    # PNG keeps screenshots/scans crisp; photos go as JPEG, much smaller at no
    # visible cost to reading. A PNG photo can be huge, so it falls back to JPEG.
    if source_format == "PNG":
        encoded = _encode(img, "PNG")
        if len(encoded) <= MAX_ENCODED_BYTES:
            return PreparedImage("image/png", encoded, width, height)
    encoded = _encode(img, "JPEG")
    if (
        len(encoded) > MAX_ENCODED_BYTES
    ):  # pragma: no cover (needs a pathological image)
        raise ImageRejectedError("Image is too detailed to send, even compressed")
    return PreparedImage("image/jpeg", encoded, width, height)


def _encode(img: Image.Image, fmt: str) -> str:
    out = io.BytesIO()
    if fmt == "PNG":
        img.save(out, format="PNG", optimize=True)
    else:
        # JPEG has no transparency: flatten onto white (transparent areas would
        # otherwise turn black, hiding dark handwriting)
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            img = background
        img.convert("RGB").save(out, format="JPEG", quality=JPEG_QUALITY)
    return base64.standard_b64encode(out.getvalue()).decode("ascii")
