"""Image preparation: decode safely, rotate, downscale, encode."""

import base64
import io

import pytest
from PIL import Image

from durango.extraction.images import ImageRejectedError, prepare_image, target_size

LIMITS = {"max_pixels": 60_000_000, "max_edge": 2576, "max_tokens": 4784}


def encode(img: Image.Image, fmt: str, **save: object) -> bytes:
    out = io.BytesIO()
    img.save(out, format=fmt, **save)
    return out.getvalue()


def decode(data_base64: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.standard_b64decode(data_base64)))


def test_small_image_is_left_at_its_size() -> None:
    prepared = prepare_image(encode(Image.new("RGB", (640, 480)), "JPEG"), **LIMITS)
    assert (prepared.width, prepared.height) == (640, 480)
    assert prepared.media_type == "image/jpeg"
    assert decode(prepared.data_base64).size == (640, 480)


def test_large_photo_is_downscaled_to_claude_limits() -> None:
    prepared = prepare_image(encode(Image.new("RGB", (4000, 3000)), "JPEG"), **LIMITS)
    # the token budget decides, not the 2576 px edge: 4000x3000 -> about 2.2k wide
    assert prepared.width < 2576
    assert abs(prepared.width / prepared.height - 4 / 3) < 0.01
    patches = -(-prepared.width // 28) * -(-prepared.height // 28)
    assert patches <= 4784
    assert decode(prepared.data_base64).size == (prepared.width, prepared.height)


def test_target_size_handles_portrait_and_fit() -> None:
    assert target_size(1000, 800, 2576, 4784) == (1000, 800)
    w, h = target_size(3000, 4000, 2576, 4784)
    assert h > w and h <= 2576


def test_exif_rotation_is_applied() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: "rotate 90° clockwise to display"
    raw = encode(Image.new("RGB", (400, 200)), "JPEG", exif=exif)
    prepared = prepare_image(raw, **LIMITS)
    assert (prepared.width, prepared.height) == (200, 400)


def test_png_stays_png() -> None:
    prepared = prepare_image(
        encode(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), "PNG"), **LIMITS
    )
    assert prepared.media_type == "image/png"


def test_transparent_webp_is_flattened_to_jpeg() -> None:
    raw = encode(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), "WEBP")
    prepared = prepare_image(raw, **LIMITS)
    assert prepared.media_type == "image/jpeg"
    assert decode(prepared.data_base64).getpixel((10, 10)) == (255, 255, 255)


def test_decompression_bomb_is_rejected_before_decoding() -> None:
    raw = encode(Image.new("L", (3000, 3000)), "PNG")  # tiny file, 9 MP declared
    with pytest.raises(ImageRejectedError, match="too large"):
        prepare_image(raw, max_pixels=1_000_000, max_edge=2576, max_tokens=4784)


def test_pillow_bomb_guard_is_an_error_not_a_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pillow's own limit (warning at MAX_IMAGE_PIXELS, error at twice that)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    raw = encode(Image.new("L", (40, 40)), "PNG")
    with pytest.raises(ImageRejectedError, match="too large"):
        prepare_image(raw, **LIMITS)


@pytest.mark.parametrize(
    "raw",
    [b"not an image at all", encode(Image.new("RGB", (10, 10)), "GIF")],
    ids=["garbage", "gif-not-allowed"],
)
def test_unsupported_or_corrupt_files_are_rejected(raw: bytes) -> None:
    with pytest.raises(ImageRejectedError, match="readable"):
        prepare_image(raw, **LIMITS)


def test_truncated_file_is_rejected() -> None:
    raw = encode(Image.new("RGB", (300, 300), (200, 10, 10)), "JPEG")
    with pytest.raises(ImageRejectedError):
        prepare_image(raw[: len(raw) // 3], **LIMITS)
