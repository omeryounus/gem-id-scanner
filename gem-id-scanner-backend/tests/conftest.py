"""Shared fixtures.

The pure-logic tests (ranking, images, security) need only Pillow. The API
tests need the full requirements plus requirements-dev.txt; they run the app
in-process through httpx.ASGITransport against a mongomock_motor database,
with uploads in a temp folder and no network.
"""
import importlib
import io
import os
import uuid

import pytest
from PIL import Image

FILE_SECRET = "test-file-url-secret-0123456789abcdef"


def require(module: str):
    """Import a test dependency. Skip locally when it is missing; in CI (CI=true) a missing one fails."""
    if os.environ.get("CI"):
        return importlib.import_module(module)
    return pytest.importorskip(module)


def fake_nominatim(q):
    if "nowhere" in q:
        return None
    return {"lat": 49.25, "lng": -123.1, "label": f"{q.title()}, Testland"}


@pytest.fixture
def server_mod(monkeypatch, tmp_path):
    require("fastapi")
    mongomock_motor = require("mongomock_motor")
    import server

    monkeypatch.setenv("ALLOW_SESSION_HEADER", "1")
    monkeypatch.setenv("FILE_URL_SECRET", FILE_SECRET)
    monkeypatch.setattr(server, "LOCAL_UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(server, "GEOCODE_INTERVAL", 0)
    monkeypatch.setattr(server, "_nominatim", fake_nominatim)

    def verify(token):
        if token.startswith("good-"):
            return "uid-" + token[len("good-"):]
        raise ValueError("invalid token")

    monkeypatch.setattr(server, "verify_id_token", verify)
    server.set_db(mongomock_motor.AsyncMongoMockClient()["fieldbench_test"])
    yield server
    server.set_db(None)


@pytest.fixture
async def client(server_mod):
    import httpx

    transport = httpx.ASGITransport(app=server_mod.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def user():
    """Headers for a fresh dev-mode user (X-Session-Id)."""
    return {"X-Session-Id": str(uuid.uuid4())}


def jpeg_bytes(size=(64, 48), color=(120, 60, 160), exif=None) -> bytes:
    buf = io.BytesIO()
    kwargs = {"exif": exif.tobytes()} if exif is not None else {}
    Image.new("RGB", size, color).save(buf, "JPEG", **kwargs)
    return buf.getvalue()


def gps_exif(orientation=None) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = "TestCam"  # Make
    if orientation:
        exif[0x0112] = orientation
    exif[0x8825] = {1: "N", 2: (49.0, 15.0, 30.0), 3: "W", 4: (123.0, 7.0, 10.0)}  # GPSInfo IFD
    return exif
