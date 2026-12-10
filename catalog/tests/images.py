"""Image files for tests, made in memory with Pillow."""

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image as PillowImage


def image_bytes(image_format="PNG", size=(4, 3), mode="RGB") -> bytes:
    buffer = io.BytesIO()
    PillowImage.new(mode, size, color=1 if mode == "1" else "red").save(buffer, image_format)
    return buffer.getvalue()


def upload(content: bytes, name="photo.png", content_type="image/png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type=content_type)
