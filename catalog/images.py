"""
Checking uploaded images.

Everything is decided from the file's content as Pillow reads it, never from
the file name or the Content-Type the client sent, which are both free text.
"""

from dataclasses import dataclass

from django.conf import settings
from PIL import Image as PillowImage
from PIL import UnidentifiedImageError
from rest_framework.exceptions import ValidationError

# The size limit is a setting (IMAGE_MAX_BYTES), as it must match the proxy in
# front of the service. The rules below are security decisions and stay in code.
#
# A small file can declare huge dimensions (a "decompression bomb") and take
# gigabytes of memory once decoded; 25 megapixels is plenty for a product photo.
MAX_IMAGE_PIXELS = 25_000_000
# Pillow's format names. No SVG: it is XML that can carry scripts, so serving
# uploaded SVGs from our own domain would invite XSS. No GIF: not needed for
# product photos.
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

INVALID_IMAGE = "Upload a valid JPEG, PNG or WebP image."


@dataclass(frozen=True)
class ImageInfo:
    format: str
    width: int
    height: int


def inspect_image(file) -> ImageInfo:
    """Validates an uploaded file and returns what it really is."""
    max_bytes = settings.IMAGE_MAX_BYTES
    if file.size > max_bytes:
        raise ValidationError(f"The image may be at most {max_bytes / 1024 / 1024:g} MB.")
    try:
        # open() reads only the header, so the checks below run before any
        # pixel is decoded; verify() then checks the file's structure.
        with PillowImage.open(file) as image:
            info = ImageInfo(image.format, image.width, image.height)
            if info.format not in ALLOWED_FORMATS:
                raise ValidationError(INVALID_IMAGE)
            if info.width * info.height > MAX_IMAGE_PIXELS:
                raise ValidationError(
                    f"The image may have at most {MAX_IMAGE_PIXELS // 1_000_000} megapixels."
                )
            image.verify()
        # verify() barely looks at JPEG data, so half a photo would pass.
        # Decoding every pixel finds any cut or broken data; the pixel limit
        # above keeps that affordable (about 0.1 s for the largest image).
        file.seek(0)
        with PillowImage.open(file) as image:
            image.load()
    except UnidentifiedImageError, PillowImage.DecompressionBombError, OSError, SyntaxError:
        # Not an image, a broken one, or one far beyond any sensible size.
        raise ValidationError(INVALID_IMAGE) from None
    finally:
        file.seek(0)  # the file is saved after this, from the start
    return info
