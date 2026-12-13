import io

import pytest
from PIL import Image

import images
from tests.conftest import gps_exif, jpeg_bytes


def test_reencode_strips_exif_gps_and_applies_orientation():
    data = jpeg_bytes(size=(40, 20), exif=gps_exif(orientation=6))
    assert Image.open(io.BytesIO(data)).getexif().get(0x8825) is not None  # the fixture really has GPS
    clean = images.reencode(data)
    out = Image.open(io.BytesIO(clean.data))
    assert clean.content_type == "image/jpeg" and clean.ext == "jpg"
    assert out.format == "JPEG"
    assert out.size == (20, 40)  # orientation 6 rotates 90 degrees
    assert dict(out.getexif()) == {}
    assert "exif" not in out.info
    assert b"TestCam" not in clean.data


def test_webp_becomes_jpeg_and_png_stays_png():
    buf = io.BytesIO()
    Image.new("RGBA", (12, 12), (10, 200, 10, 128)).save(buf, "WEBP")
    assert images.reencode(buf.getvalue()).content_type == "image/jpeg"

    buf = io.BytesIO()
    Image.new("RGBA", (12, 12)).save(buf, "PNG", exif=gps_exif().tobytes())
    clean = images.reencode(buf.getvalue())
    out = Image.open(io.BytesIO(clean.data))
    out.load()
    assert clean.content_type == "image/png" and out.format == "PNG"
    assert dict(out.getexif()) == {} and "exif" not in out.info


@pytest.mark.parametrize("data", [b"", b"not an image", b"GIF89a" + b"\x00" * 40])
def test_undecodable_rejected(data):
    with pytest.raises(images.ImageRejected) as err:
        images.reencode(data)
    assert err.value.status == 400


def test_gif_rejected():
    buf = io.BytesIO()
    Image.new("L", (8, 8)).save(buf, "GIF")
    with pytest.raises(images.ImageRejected) as err:
        images.reencode(buf.getvalue())
    assert err.value.status == 400


def test_pixel_limit(monkeypatch):
    assert Image.MAX_IMAGE_PIXELS == images.MAX_PIXELS == 40_000_000
    monkeypatch.setattr(images, "MAX_PIXELS", 100)
    with pytest.raises(images.ImageRejected) as err:
        images.reencode(jpeg_bytes(size=(20, 20)))
    assert err.value.status == 413


def test_byte_limit(monkeypatch):
    monkeypatch.setattr(images, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(images.ImageRejected) as err:
        images.reencode(jpeg_bytes())
    assert err.value.status == 413
