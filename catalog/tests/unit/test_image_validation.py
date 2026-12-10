"""What counts as an acceptable image upload. No database."""

import pytest
from rest_framework.exceptions import ValidationError

from catalog.images import inspect_image
from catalog.tests.images import image_bytes, upload


# Both open without complaint, as open() reads only the header; only the full
# check of the file's structure finds them.
def cut_in_pixel_data() -> bytes:
    content = image_bytes("PNG", size=(40, 30))
    return content[: content.index(b"IDAT") + 10]


def corrupted_pixel_data() -> bytes:
    content = bytearray(image_bytes("PNG", size=(40, 30)))
    content[content.index(b"IDAT") + 6] ^= 0xFF  # the checksum no longer matches
    return bytes(content)


# Passes verify() too, which hardly reads JPEG data; only decoding it finds
# the missing end.
def cut_jpeg() -> bytes:
    content = image_bytes("JPEG", size=(40, 30))
    return content[: content.index(b"\xff\xda") + 20]  # a few bytes into the scan


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "WEBP"])
def test_supported_formats_are_read_from_the_content(image_format):
    info = inspect_image(upload(image_bytes(image_format, size=(40, 30))))

    assert (info.format, info.width, info.height) == (image_format, 40, 30)


def test_name_and_content_type_from_the_client_are_ignored():
    # A JPEG sent as "photo.png" with Content-Type image/png is a JPEG.
    info = inspect_image(upload(image_bytes("JPEG"), name="photo.png", content_type="image/png"))

    assert info.format == "JPEG"


@pytest.mark.parametrize(
    "content",
    [
        b"just some text",
        b"",
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        image_bytes("GIF"),
        image_bytes("BMP"),
        cut_in_pixel_data(),
        corrupted_pixel_data(),
        cut_jpeg(),
    ],
    ids=["text", "empty", "svg", "gif", "bmp", "cut-off png", "corrupted png", "cut-off jpeg"],
)
def test_anything_else_is_rejected(content):
    with pytest.raises(ValidationError, match="valid JPEG, PNG or WebP"):
        inspect_image(upload(content, name="photo.png"))


def test_file_over_the_size_limit_is_rejected_before_reading_it(settings):
    content = image_bytes("PNG")
    settings.IMAGE_MAX_BYTES = len(content) - 1

    with pytest.raises(ValidationError, match="at most"):
        inspect_image(upload(content))


def test_file_at_the_size_limit_is_accepted(settings):
    content = image_bytes("PNG")
    settings.IMAGE_MAX_BYTES = len(content)

    assert inspect_image(upload(content)).format == "PNG"


def test_default_size_limit_is_5_mb():
    with pytest.raises(ValidationError, match="at most 5 MB"):
        inspect_image(upload(b"\0" * (5 * 1024 * 1024 + 1)))


def test_image_with_too_many_pixels_is_rejected():
    # 30 megapixels in a file of a few kilobytes: decoding it would take far
    # more memory than its size suggests.
    content = image_bytes("PNG", size=(6000, 5000), mode="1")
    assert len(content) < 100_000

    with pytest.raises(ValidationError, match="at most 25 megapixels"):
        inspect_image(upload(content))


def test_decompression_bomb_is_rejected():
    # Beyond Pillow's own limit, opening it already fails.
    content = image_bytes("PNG", size=(20_000, 20_000), mode="1")

    with pytest.raises(ValidationError):
        inspect_image(upload(content))


def test_file_is_rewound_for_saving():
    file = upload(image_bytes("PNG"))

    inspect_image(file)

    assert file.tell() == 0
