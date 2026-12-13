"""Decode, normalise and re-encode uploaded photos.

Every upload is decoded with Pillow, rotated upright from its EXIF
orientation, and written out again without EXIF, GPS, XMP or text chunks.
The stored content type comes from the decoded format, never from the
client's header. Pure functions only, so tests can run without FastAPI.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps

# Pillow raises DecompressionBombError above twice this and warns above it.
# We reject anything above it ourselves, so the limit is explicit.
MAX_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
JPEG_QUALITY = 88

# Decoded format -> output format. MPO is the multi-picture JPEG many phones write.
_OUTPUT = {"JPEG": "JPEG", "MPO": "JPEG", "WEBP": "JPEG", "PNG": "PNG"}
_TYPES = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png")}
_PNG_MODES = {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}


class ImageRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class CleanImage:
    data: bytes
    content_type: str
    ext: str
    image: Image.Image  # upright, decoded pixels, for colour analysis


def reencode(data: bytes) -> CleanImage:
    """Return a metadata-free re-encode of ``data``.

    Raises ImageRejected(413) for oversized input and ImageRejected(400) for
    anything Pillow cannot decode as JPEG, PNG or WEBP.
    """
    if not data:
        raise ImageRejected(400, "The photo is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageRejected(413, "Photo is larger than 12 MB")
    try:
        src = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"])
        fmt = (src.format or "").upper()
        if fmt not in _OUTPUT:
            raise ImageRejected(400, "Use a JPEG, PNG or WEBP photo")
        if src.width * src.height > MAX_PIXELS:
            raise ImageRejected(413, "Photo has too many pixels")
        src.load()
        upright = ImageOps.exif_transpose(src)
    except ImageRejected:
        raise
    except Image.DecompressionBombError:
        raise ImageRejected(413, "Photo has too many pixels")
    except Exception:
        raise ImageRejected(400, "That file isn't a readable JPEG, PNG or WEBP image")

    icc = src.info.get("icc_profile")
    out_fmt = _OUTPUT[fmt]
    clean = upright.copy()
    clean.info = {}  # drop exif, xmp, comments and text chunks carried over from the source
    extra = {"icc_profile": icc} if icc else {}
    buf = io.BytesIO()
    try:
        if out_fmt == "JPEG":
            if clean.mode not in ("RGB", "L"):
                clean = clean.convert("RGB")
                extra = {}  # a CMYK or palette profile no longer matches the converted pixels
            clean.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True, exif=b"", **extra)
        else:
            if clean.mode not in _PNG_MODES:
                clean = clean.convert("RGBA")
                extra = {}
            clean.save(buf, "PNG", exif=b"", **extra)
    except Exception:
        raise ImageRejected(400, "That photo could not be re-encoded")
    content_type, ext = _TYPES[out_fmt]
    return CleanImage(data=buf.getvalue(), content_type=content_type, ext=ext, image=upright)
