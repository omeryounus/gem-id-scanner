"""API tests: the app runs in-process against mongomock_motor (see conftest.py)."""
import io
import json
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from PIL import Image

from tests.conftest import FILE_SECRET, gps_exif, jpeg_bytes

def bearer(name="alice"):
    return {"Authorization": f"Bearer good-{name}"}


def hybrid(engine="shortlist", **extra):
    body = {"engine": engine, "candidates": [{"id": "amethyst", "confidence": 0.7, "why": "purple"},
                                            {"id": "fluorite", "confidence": 0.2}], **extra}
    return {"result": json.dumps(body)}


async def upload(client, headers, data=None, content_type="image/jpeg"):
    files = {"file": ("specimen.jpg", data or jpeg_bytes(), content_type)}
    r = await client.post("/api/photos", headers=headers, files=files, data={"source": "web"})
    assert r.status_code == 200, r.text
    return r.json()


def url_parts(url):
    u = urlparse(url)
    q = parse_qs(u.query)
    return unquote(u.path[len("/api/files/"):]), int(q["exp"][0]), q["sig"][0]


# ---------- auth ----------
async def test_missing_credentials_rejected(client):
    r = await client.get("/api/usage")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"


async def test_session_header_needs_dev_flag(client, monkeypatch, user):
    monkeypatch.delenv("ALLOW_SESSION_HEADER")
    monkeypatch.setenv("FILE_URL_SECRET", FILE_SECRET)
    assert (await client.get("/api/usage", headers=user)).status_code == 401
    monkeypatch.setenv("ALLOW_SESSION_HEADER", "1")
    assert (await client.get("/api/usage", headers=user)).status_code == 200


async def test_bad_session_header_format(client):
    assert (await client.get("/api/usage", headers={"X-Session-Id": "not-a-uuid"})).status_code == 400


async def test_bad_token_rejected_even_in_dev(client, user):
    r = await client.get("/api/usage", headers={**user, "Authorization": "Bearer forged"})
    assert r.status_code == 401


async def test_token_keys_data_on_uid(client, server_mod, user):
    r = await client.post("/api/records", headers=bearer("alice"), json={"name": "Point"})
    assert r.status_code == 200, r.text
    assert "session_id" not in r.json()
    stored = await server_mod.db.records.find_one({"id": r.json()["id"]})
    assert stored["session_id"] == "uid-alice"
    assert len((await client.get("/api/records", headers=bearer("alice"))).json()) == 1
    assert (await client.get("/api/records", headers=bearer("bob"))).json() == []
    assert (await client.get("/api/records", headers=user)).json() == []


async def test_claim_legacy_session(client, server_mod, user):
    r = await client.post("/api/records", headers=user, json={"name": "Old save"})
    assert r.status_code == 200
    assert (await client.post("/api/session/claim", headers=user)).status_code == 401  # needs a token
    r = await client.post("/api/session/claim", headers={**user, **bearer("carol")})
    assert r.status_code == 200 and r.json()["moved"]["records"] == 1
    assert [x["name"] for x in (await client.get("/api/records", headers=bearer("carol"))).json()] == ["Old save"]
    assert (await client.get("/api/records", headers=user)).json() == []


# ---------- uploads and signed URLs ----------
async def test_upload_reencodes_and_strips_gps(client, server_mod, user):
    data = jpeg_bytes(size=(40, 20), exif=gps_exif(orientation=6))
    # The client claims PNG; the server goes by the decoded bytes.
    photo = await upload(client, user, data, content_type="image/png")
    assert photo["content_type"] == "image/jpeg"
    assert photo["storage_path"].endswith(".jpg")
    assert user["X-Session-Id"] not in photo["storage_path"]
    stored = (server_mod.LOCAL_UPLOADS / photo["storage_path"]).read_bytes()
    assert stored != data and b"TestCam" not in stored
    img = Image.open(io.BytesIO(stored))
    assert dict(img.getexif()) == {} and img.size == (20, 40)
    assert photo["size"] == len(stored)


async def test_undecodable_upload_rejected(client, user):
    r = await client.post("/api/photos", headers=user, files={"file": ("x.jpg", b"definitely not a jpeg", "image/jpeg")})
    assert r.status_code == 400


async def test_signed_url_valid_expired_tampered(client, server_mod, user):
    photo = await upload(client, user)
    url = photo["url"]
    r = await client.get(url)  # no auth headers: the signature is the credential
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"].startswith("private")
    Image.open(io.BytesIO(r.content)).verify()

    path, exp, sig = url_parts(url)
    assert (await client.get(f"/api/files/{path}?exp={exp}&sig={'0' * len(sig)}")).status_code == 403
    assert (await client.get(f"/api/files/{path}?exp={exp + 3600}&sig={sig}")).status_code == 403
    old = server_mod.security.signed_file_url(FILE_SECRET.encode(), path, now=time.time() - 3 * 3600)
    assert (await client.get(old)).status_code == 403
    assert (await client.get(f"/api/files/{path}?sid={user['X-Session-Id']}")).status_code == 422  # ?sid= is gone


async def test_delete_photo_removes_bytes_and_url(client, server_mod, user):
    photo = await upload(client, user)
    file_path = server_mod.LOCAL_UPLOADS / photo["storage_path"]
    assert file_path.exists()
    rec = (await client.post("/api/records", headers=user, json={"name": "With photo", "photo_id": photo["id"]})).json()
    assert rec["photo_path"] == photo["storage_path"] and rec["photo_url"]

    assert (await client.delete(f"/api/photos/{photo['id']}", headers=user)).json() == {"ok": True}
    assert not file_path.exists()
    assert (await client.get(photo["url"])).status_code == 404
    assert (await client.get("/api/photos", headers=user)).json() == []
    rec = (await client.get("/api/records", headers=user)).json()[0]
    assert rec["photo_path"] is None and rec["photo_url"] is None
    assert (await client.delete(f"/api/photos/{photo['id']}", headers=user)).status_code == 404


# ---------- records: ownership of photo and analysis ----------
async def test_record_rejects_foreign_photo_and_analysis(client, user):
    other = {"X-Session-Id": str(uuid.uuid4())}
    theirs = await upload(client, other)
    for body in ({"photo_id": theirs["id"]}, {"photo_path": theirs["storage_path"]},
                 {"photo_id": "missing"}, {"photo_path": "field-bench/uploads/x/y.jpg"}):
        r = await client.post("/api/records", headers=user, json={"name": "Mine", **body})
        assert r.status_code == 400, body

    analysis = (await client.post("/api/analyses", headers=other, data=hybrid())).json()
    r = await client.post("/api/records", headers=user, json={"name": "Mine", "analysis_id": analysis["id"]})
    assert r.status_code == 400

    mine = await upload(client, user)
    r = await client.post("/api/records", headers=user, json={"name": "Mine", "photo_path": mine["storage_path"]})
    assert r.status_code == 200 and r.json()["photo_id"] == mine["id"]
    assert (await client.get("/api/records", headers=other)).json() == []


async def test_record_with_own_analysis_and_photo(client, user):
    r = await client.post("/api/identify", headers=user, files={"file": ("s.jpg", jpeg_bytes(), "image/jpeg")})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["photo_url"].startswith("/api/files/") and a["photo_id"]
    assert a["top"]["mineral_id"] in {c["mineral_id"] for c in a["candidates"]}
    r = await client.post("/api/records", headers=user,
                          json={"name": a["top"]["name"], "analysis_id": a["id"], "photo_id": a["photo_id"]})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["photo_path"] == a["photo_path"] and rec["analysis_id"] == a["id"]
    assert "share_token" not in rec


# ---------- sharing ----------
async def test_share_is_opt_in_and_revocable(client, server_mod, user):
    photo = await upload(client, user)
    rec = (await client.post("/api/records", headers=user, json={
        "name": "Shared point", "location": "Secret Quarry", "notes": "private", "photo_id": photo["id"]})).json()
    assert "share_token" not in rec
    await client.get("/api/records", headers=user)
    stored = await server_mod.db.records.find_one({"id": rec["id"]})
    assert "share_token" not in stored  # GET never writes a token

    r = await client.post(f"/api/records/{rec['id']}/share", headers=user)
    assert r.status_code == 200
    token = r.json()["share_token"]
    assert token and r.json()["show_location"] is False

    pub = (await client.get(f"/api/specimens/{token}")).json()
    assert pub["name"] == "Shared point" and pub["has_photo"] is True
    for hidden in ("location", "notes", "photo_path", "session_id", "lat", "lng", "share_token"):
        assert hidden not in pub
    ph = await client.get(f"/api/specimens/{token}/photo")
    assert ph.status_code == 200
    assert "no-store" in ph.headers["cache-control"] and "public" not in ph.headers["cache-control"]

    r = await client.post(f"/api/records/{rec['id']}/share", headers=user, json={"show_location": True})
    assert r.json()["share_token"] == token  # re-sharing keeps the link
    assert (await client.get(f"/api/specimens/{token}")).json()["location"] == "Secret Quarry"

    other = {"X-Session-Id": str(uuid.uuid4())}
    assert (await client.post(f"/api/records/{rec['id']}/share", headers=other)).status_code == 404
    assert (await client.delete(f"/api/records/{rec['id']}/share", headers=other)).status_code == 404

    r = await client.delete(f"/api/records/{rec['id']}/share", headers=user)
    assert r.status_code == 200 and "share_token" not in r.json()
    assert (await client.get(f"/api/specimens/{token}")).status_code == 404
    assert (await client.get(f"/api/specimens/{token}/photo")).status_code == 404


async def test_deleting_record_kills_share_link(client, user):
    rec = (await client.post("/api/records", headers=user, json={"name": "Gone"})).json()
    token = (await client.post(f"/api/records/{rec['id']}/share", headers=user)).json()["share_token"]
    assert (await client.delete(f"/api/records/{rec['id']}", headers=user)).status_code == 200
    assert (await client.get(f"/api/specimens/{token}")).status_code == 404


# ---------- limits ----------
async def test_daily_scan_limit_uses_counter(client, server_mod, user):
    tz = {"X-Timezone": "UTC"}
    for _ in range(server_mod.SCAN_LIMIT):
        r = await client.post("/api/analyses", headers={**user, **tz}, data=hybrid())
        assert r.status_code == 200, r.text
    r = await client.post("/api/analyses", headers={**user, **tz}, data=hybrid())
    assert r.status_code == 429
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    counter = await server_mod.db.usage_counters.find_one({"_id": f"scan:{user['X-Session-Id']}:{day}"})
    assert counter["n"] == server_mod.SCAN_LIMIT  # the refused scan was rolled back
    usage = (await client.get("/api/usage", headers={**user, **tz})).json()
    assert usage["scans_today"] == server_mod.SCAN_LIMIT


async def test_failed_scan_does_not_use_quota(client, server_mod, user):
    r = await client.post("/api/identify", headers=user, files={"file": ("x.jpg", b"nope", "image/jpeg")})
    assert r.status_code == 400
    assert (await client.get("/api/usage", headers=user)).json()["scans_today"] == 0
    assert (await client.post("/api/analyses", headers=user, data={"result": "{bad json"})).status_code == 400
    assert (await client.get("/api/usage", headers=user)).json()["scans_today"] == 0


async def test_save_limit(client, server_mod, user):
    for i in range(server_mod.SAVE_LIMIT):
        assert (await client.post("/api/records", headers=user, json={"name": f"r{i}"})).status_code == 200
    assert (await client.post("/api/records", headers=user, json={"name": "one too many"})).status_code == 429
    assert await server_mod.db.records.count_documents({"session_id": user["X-Session-Id"]}) == server_mod.SAVE_LIMIT


# ---------- X-Timezone ----------
async def test_timezone_header_sets_the_day(client, server_mod, user):
    east = (await client.post("/api/analyses", headers={**user, "X-Timezone": "Pacific/Kiritimati"}, data=hybrid())).json()
    west = (await client.post("/api/analyses", headers={**user, "X-Timezone": "Etc/GMT+12"}, data=hybrid())).json()
    # UTC+14 and UTC-12 are 26 hours apart, so their dates always differ.
    assert east["day"] != west["day"] and east["day"] > west["day"]
    sid = user["X-Session-Id"]
    assert (await server_mod.db.usage_counters.find_one({"_id": f"scan:{sid}:{east['day']}"}))["n"] == 1
    assert (await server_mod.db.usage_counters.find_one({"_id": f"scan:{sid}:{west['day']}"}))["n"] == 1


async def test_bad_timezone_falls_back_to_utc(client, user):
    before = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    r = await client.post("/api/analyses", headers={**user, "X-Timezone": "Mars/Olympus_Mons"}, data=hybrid())
    after = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert r.status_code == 200 and r.json()["day"] in {before, after}


# ---------- geocoding runs after the response ----------
async def test_geocode_runs_in_background(client, user):
    r = await client.post("/api/records", headers=user, json={"name": "Placed", "location": "Quarry Town"})
    assert r.status_code == 200
    assert r.json()["lat"] is None  # the response did not wait for the lookup
    rec = (await client.get("/api/records", headers=user)).json()[0]
    assert rec["lat"] == 49.25 and rec["geo_q"] == "Quarry Town" and rec["geo_manual"] is False

    r = await client.patch(f"/api/records/{rec['id']}", headers=user, json={"lat": 10.0, "lng": 20.0})
    assert r.json()["geo_manual"] is True
    await client.patch(f"/api/records/{rec['id']}", headers=user, json={"location": "Nowhere At All"})
    rec = (await client.get("/api/records", headers=user)).json()[0]
    assert rec["lat"] == 10.0  # a miss keeps the hand-placed pin


async def test_geocode_endpoint_queues(client, server_mod, user):
    await server_mod.db.records.insert_one({"id": "r1", "session_id": user["X-Session-Id"], "name": "Legacy",
                                            "location": "Quarry Town", "lat": None, "geo_q": None,
                                            "created_at": "2026-01-01T00:00:00+00:00", "tags": []})
    r = await client.post("/api/records/geocode", headers=user)
    assert r.json()["queued"] == 1
    rec = (await client.get("/api/records", headers=user)).json()[0]
    assert rec["lat"] == 49.25


# ---------- startup config ----------
def test_config_requires_secret_outside_dev(server_mod, monkeypatch):
    monkeypatch.delenv("ALLOW_SESSION_HEADER")
    monkeypatch.delenv("FILE_URL_SECRET")
    monkeypatch.setenv("CORS_ORIGINS", "https://example.test")
    with pytest.raises(server_mod.ConfigError):
        server_mod.check_config()
    monkeypatch.setenv("FILE_URL_SECRET", "short")
    with pytest.raises(server_mod.ConfigError):
        server_mod.check_config()
    monkeypatch.setenv("FILE_URL_SECRET", FILE_SECRET)
    server_mod.check_config()
    monkeypatch.delenv("CORS_ORIGINS")
    with pytest.raises(server_mod.ConfigError):
        server_mod.check_config()


def test_cors_origins(server_mod, monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://a.test, *, https://b.test/")
    assert server_mod.cors_origins() == ["https://a.test", "https://b.test"]
    monkeypatch.delenv("CORS_ORIGINS")
    monkeypatch.delenv("ALLOW_SESSION_HEADER")
    assert server_mod.cors_origins() == []


def test_get_db_error_is_clear(server_mod, monkeypatch):
    server_mod.set_db(None)
    monkeypatch.delenv("MONGO_URL", raising=False)
    with pytest.raises(server_mod.ConfigError, match="MONGO_URL"):
        server_mod.get_db()
