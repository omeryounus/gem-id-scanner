import asyncio
import logging
import os
import re
import secrets
import uuid
import weakref
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal, Optional

import requests
from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel, ReturnDocument
from pymongo.errors import DuplicateKeyError
from starlette.middleware.cors import CORSMiddleware

import images
import security
from minerals_data import MINERAL_INDEX, MINERALS
from ranking import (
    CONFIDENCE_CAP,
    ON_DEVICE_CAP,
    color_shortlist,
    score_candidates,
    separating_tests,
    shortlist_candidates,
    shortlist_minerals,
)

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

SCAN_LIMIT = 5
SAVE_LIMIT = 20
GALLERY_LIMIT = 200
APP_NAME = "field-bench"


class ConfigError(RuntimeError):
    """The server is missing configuration it cannot run without."""


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def dev_mode() -> bool:
    """ALLOW_SESSION_HEADER=1 marks a local or test server. Never set it in production."""
    return env_flag("ALLOW_SESSION_HEADER")


# ---------- Database ----------
# The client is created on first use, so importing this module never needs
# MONGO_URL. Tests call set_db() with a mongomock_motor database instead.
_client = None
_database = None


def get_db():
    global _client, _database
    if _database is None:
        url = os.environ.get("MONGO_URL", "").strip()
        name = os.environ.get("DB_NAME", "").strip()
        if not url or not name:
            raise ConfigError("MONGO_URL and DB_NAME must be set, in the environment or in gem-id-scanner-backend/.env")
        from motor.motor_asyncio import AsyncIOMotorClient

        _client = AsyncIOMotorClient(url)
        _database = _client[name]
    return _database


def set_db(database, client=None) -> None:
    """Replace the database (tests). Pass None to go back to MONGO_URL."""
    global _client, _database
    _database, _client = database, client


class _LazyDb:
    def __getattr__(self, name):
        return getattr(get_db(), name)

    def __getitem__(self, name):
        return get_db()[name]


db = _LazyDb()

INDEXES: dict[str, list[IndexModel]] = {
    "analyses": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("session_id", ASCENDING), ("created_at", DESCENDING)], name="session_created"),
        IndexModel([("session_id", ASCENDING), ("day", ASCENDING)], name="session_day"),
    ],
    "photos": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("session_id", ASCENDING), ("created_at", DESCENDING)], name="session_created"),
        IndexModel([("storage_path", ASCENDING)], name="storage_path"),
    ],
    "records": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("session_id", ASCENDING), ("created_at", DESCENDING)], name="session_created"),
        IndexModel([("share_token", ASCENDING)], name="share_token", unique=True, sparse=True),
    ],
    "geocache": [
        IndexModel([("q", ASCENDING)], name="q", unique=True),
    ],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)


# ---------- Photo storage ----------
# Photos are written under UPLOADS_DIR (default ./uploads). Tests replace LOCAL_UPLOADS.
LOCAL_UPLOADS = Path(os.environ.get("UPLOADS_DIR") or ROOT_DIR / "uploads")


def local_file(path: str) -> Path:
    root = Path(LOCAL_UPLOADS).resolve()
    dest = (root / path).resolve()
    if dest == root or root not in dest.parents:
        raise ValueError("invalid storage path")
    return dest


def init_storage() -> None:
    Path(LOCAL_UPLOADS).mkdir(parents=True, exist_ok=True)


def put_object(path: str, data: bytes) -> None:
    dest = local_file(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)


def get_object(path: str) -> bytes:
    return local_file(path).read_bytes()


def delete_object(path: str) -> None:
    with suppress(ValueError):
        local_file(path).unlink(missing_ok=True)


# ---------- Signed photo URLs ----------
_generated_secret: Optional[bytes] = None


def file_url_secret() -> bytes:
    """FILE_URL_SECRET, or a random per-process secret on a dev server."""
    global _generated_secret
    value = os.environ.get("FILE_URL_SECRET", "").strip()
    if value:
        if len(value) < 32:
            raise ConfigError("FILE_URL_SECRET must be at least 32 characters long")
        return value.encode()
    if dev_mode():
        if _generated_secret is None:
            _generated_secret = secrets.token_bytes(32)
            logger.warning("FILE_URL_SECRET is not set; using a random secret. Photo URLs stop working when the server restarts.")
        return _generated_secret
    raise ConfigError(
        "FILE_URL_SECRET is not set. Photo URLs are signed with it. Generate one with "
        "`python -c \"import secrets; print(secrets.token_hex(32))\"`."
    )


def signed_url(path: str) -> str:
    return security.signed_file_url(file_url_secret(), path)


def with_photo_url(doc: dict) -> dict:
    """Add photo_url (a signed relative URL) next to photo_path."""
    doc["photo_url"] = signed_url(doc["photo_path"]) if doc.get("photo_path") else None
    return doc


def photo_out(photo: dict) -> dict:
    out = {k: v for k, v in photo.items() if k not in ("_id", "session_id")}
    out["url"] = signed_url(out["storage_path"])
    return out


# ---------- Day boundary ----------
def today(tz=timezone.utc) -> str:
    return security.day_for(tz)


async def user_day(
    x_timezone: Optional[str] = Header(
        None, description="IANA time zone (for example America/Vancouver). Daily limits reset at midnight there; UTC if missing or unknown."
    ),
) -> str:
    return today(security.resolve_timezone(x_timezone))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- Auth ----------
UUID_RE = re.compile(r"^[0-9a-fA-F-]{32,36}$")

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="FirebaseIdToken", description="Firebase Auth ID token (anonymous sign-in is fine).")
session_header = APIKeyHeader(
    name="X-Session-Id", auto_error=False, scheme_name="DevSessionId",
    description="Development only. Accepted when the server runs with ALLOW_SESSION_HEADER=1.",
)

_firebase_app = None


def firebase_app():
    """The firebase-admin app, initialised on first use.

    Credentials come from GOOGLE_APPLICATION_CREDENTIALS or the platform
    default. Verifying ID tokens only needs the project id, from
    FIREBASE_PROJECT_ID (or GOOGLE_CLOUD_PROJECT / the credentials).
    """
    global _firebase_app
    if _firebase_app is None:
        import firebase_admin

        project = os.environ.get("FIREBASE_PROJECT_ID", "").strip()
        try:
            _firebase_app = firebase_admin.get_app()
        except ValueError:
            _firebase_app = firebase_admin.initialize_app(options={"projectId": project} if project else None)
    return _firebase_app


def verify_id_token(token: str) -> str:
    """Verify a Firebase ID token and return its uid. Raises on any failure."""
    from firebase_admin import auth

    decoded = auth.verify_id_token(token, app=firebase_app())
    uid = decoded.get("uid") or decoded.get("sub")
    if not uid:
        raise ValueError("ID token has no uid")
    return uid


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


async def uid_from_bearer(creds: Optional[HTTPAuthorizationCredentials]) -> str:
    if creds is None or not creds.credentials:
        raise _unauthorized("Sign-in required")
    try:
        return await asyncio.to_thread(verify_id_token, creds.credentials)
    except Exception as exc:
        if type(exc).__name__ == "CertificateFetchError":
            logger.error("Could not fetch Firebase token certificates: %s", exc)
            raise HTTPException(503, "Sign-in check is unavailable, try again shortly")
        logger.info("Rejected ID token: %s", type(exc).__name__)
        raise _unauthorized("Invalid or expired sign-in token")


async def session_id(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_session_id: Optional[str] = Depends(session_header),
) -> str:
    """The caller's user id. Stored in the `session_id` field of every document.

    A Firebase ID token (Authorization: Bearer) is required. Only a server with
    ALLOW_SESSION_HEADER=1 also accepts the legacy client-chosen X-Session-Id.
    """
    if creds is not None:
        return await uid_from_bearer(creds)
    if x_session_id and dev_mode():
        if not UUID_RE.match(x_session_id):
            raise HTTPException(400, "Invalid session id")
        return x_session_id
    raise _unauthorized("Sign-in required")


# ---------- Daily scan counter ----------
# One counter document per user per day. $inc is atomic, so two requests at
# once cannot both take the last scan.
def _scan_key(sid: str, day: str) -> dict:
    return {"_id": f"scan:{sid}:{day}"}


async def reserve_scan(sid: str, day: str) -> None:
    update = {"$inc": {"n": 1}, "$setOnInsert": {"session_id": sid, "day": day, "kind": "scan", "created_at": now_iso()}}
    doc = None
    for attempt in range(2):
        try:
            doc = await db.usage_counters.find_one_and_update(
                _scan_key(sid, day), update, upsert=True, return_document=ReturnDocument.AFTER)
            break
        except DuplicateKeyError:  # two first scans of the day raced on the upsert
            if attempt:
                raise
    if doc["n"] > SCAN_LIMIT:
        await release_scan(sid, day)
        raise HTTPException(429, f"Daily limit reached: {SCAN_LIMIT} scans per day")


async def release_scan(sid: str, day: str) -> None:
    await db.usage_counters.update_one(_scan_key(sid, day), {"$inc": {"n": -1}})


async def scans_used(sid: str, day: str) -> int:
    doc = await db.usage_counters.find_one(_scan_key(sid, day))
    return max(0, min(int(doc.get("n", 0)), SCAN_LIMIT)) if doc else 0


# ---------- Models ----------
class RecordIn(BaseModel):
    mineral_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    notes: str = Field("", max_length=4000)
    weight: Optional[float] = Field(None, ge=0)
    weight_unit: Literal["g", "ct"] = "g"
    location: str = Field("", max_length=200)
    form: str = Field("Raw", max_length=40)
    favorite: bool = False
    confirmed: Literal["unconfirmed", "confirmed", "disputed"] = "unconfirmed"
    tags: List[str] = Field(default_factory=list, max_length=20)
    analysis_id: Optional[str] = Field(None, max_length=64, description="One of the caller's analyses")
    photo_id: Optional[str] = Field(None, max_length=64, description="One of the caller's photos")
    photo_path: Optional[str] = Field(
        None, max_length=300, description="Deprecated. Accepted only when it is the storage_path of one of the caller's photos.")


class RecordPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    mineral_id: Optional[str] = None
    notes: Optional[str] = Field(None, max_length=4000)
    weight: Optional[float] = Field(None, ge=0)
    weight_unit: Optional[Literal["g", "ct"]] = None
    location: Optional[str] = Field(None, max_length=200)
    form: Optional[str] = Field(None, max_length=40)
    favorite: Optional[bool] = None
    confirmed: Optional[Literal["unconfirmed", "confirmed", "disputed"]] = None
    tags: Optional[List[str]] = Field(None, max_length=20)
    lat: Optional[float] = Field(None, ge=-90, le=90)
    lng: Optional[float] = Field(None, ge=-180, le=180)


class ShareIn(BaseModel):
    show_location: bool = Field(False, description="Show the record's location on the public page")


class BenchStep(BaseModel):
    test: str = Field(max_length=60)
    a_name: str = Field(max_length=80)
    b_name: str = Field(max_length=80)
    answer: Literal["a", "b", "unsure", "none"]


class BenchRunIn(BaseModel):
    status: Literal["unconfirmed", "confirmed", "disputed"]
    winner: Optional[str] = None
    text: str = Field(max_length=300)
    steps: List[BenchStep] = Field(max_length=40)


class HybridCandidate(BaseModel):
    id: str = Field(max_length=80)
    confidence: float = 0
    why: str = Field("", max_length=300)


class ColorBit(BaseModel):
    color: str = Field(max_length=24)
    hex: str = Field("", max_length=16)
    share: float = 0


class ShortBit(BaseModel):
    id: str = Field(max_length=80)
    score: float = 0


class HybridIn(BaseModel):
    """A rank already produced in the browser by Firebase AI Logic."""
    engine: Literal["on_device", "cloud_text", "cloud_vision", "shortlist"]
    model: str = Field("", max_length=120)
    summary: str = Field("", max_length=800)
    candidates: List[HybridCandidate] = Field(default_factory=list, max_length=5)
    color_shortlist: List[ColorBit] = Field(default_factory=list, max_length=6)
    shortlist: List[ShortBit] = Field(default_factory=list, max_length=8)


# ---------- App ----------
DEV_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


def cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ORIGINS")
    if raw is None:
        return list(DEV_ORIGINS) if dev_mode() else []
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if "*" in origins:
        logger.warning("CORS_ORIGINS contains '*'; it is ignored. List the web origins explicitly.")
        origins = [o for o in origins if o != "*"]
    return origins


def check_config() -> None:
    """Fail fast at startup instead of on the first request."""
    file_url_secret()
    if dev_mode():
        logger.warning("ALLOW_SESSION_HEADER=1: X-Session-Id is accepted without a Firebase token. Never use this in production.")
        return
    if os.environ.get("CORS_ORIGINS") is None:
        raise ConfigError("CORS_ORIGINS is not set. List the web app's origins, comma separated (an empty value allows none).")
    if not (os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")):
        logger.warning("FIREBASE_PROJECT_ID is not set; ID tokens can only be verified if the credentials name a project.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_config()
    get_db()
    index_task = asyncio.create_task(ensure_indexes())
    try:
        await asyncio.to_thread(init_storage)
        logger.info("Storage initialized")
    except Exception as e:
        logger.error(f"Storage init failed: {e}")
    try:
        yield
    finally:
        index_task.cancel()
        with suppress(asyncio.CancelledError):
            await index_task
        if _client is not None:
            _client.close()


app = FastAPI(title="Gem ID Scanner API", version="1.0.0", lifespan=lifespan)
api = APIRouter(prefix="/api")


@api.get("/")
async def root():
    return {"service": "field-bench", "ok": True}


@api.get("/minerals")
async def list_minerals():
    return MINERALS


@api.get("/minerals/{mid}")
async def get_mineral(mid: str):
    m = MINERAL_INDEX.get(mid)
    if not m:
        raise HTTPException(404, "Mineral not found")
    looks = [{"mineral": MINERAL_INDEX[x], "tests": separating_tests(m, MINERAL_INDEX[x])} for x in m["lookalikes"] if x in MINERAL_INDEX]
    return {**m, "lookalike_details": looks}


@api.get("/usage")
async def usage(sid: str = Depends(session_id), day: str = Depends(user_day)):
    scans = await scans_used(sid, day)
    saved = await db.records.count_documents({"session_id": sid})
    return {"scans_today": scans, "scan_limit": SCAN_LIMIT, "saved": saved, "save_limit": SAVE_LIMIT}


async def read_upload(file: UploadFile) -> images.CleanImage:
    """Read, decode and re-encode an upload. The client's content type is ignored."""
    data = await file.read(images.MAX_UPLOAD_BYTES + 1)
    try:
        return await asyncio.to_thread(images.reencode, data)
    except images.ImageRejected as exc:
        raise HTTPException(exc.status, exc.detail)


async def store_photo(sid: str, clean: images.CleanImage, source: str, analysis_id=None, label=None, confidence=None,
                      cap: Optional[int] = None) -> dict:
    path = f"{APP_NAME}/uploads/{security.user_dir(sid)}/{uuid.uuid4()}.{clean.ext}"
    await asyncio.to_thread(put_object, path, clean.data)
    photo = {"id": str(uuid.uuid4()), "session_id": sid, "storage_path": path, "content_type": clean.content_type,
             "source": source, "analysis_id": analysis_id, "label": label, "confidence": confidence,
             "size": len(clean.data), "is_deleted": False, "created_at": now_iso()}
    await db.photos.insert_one(dict(photo))
    # Insert, then count: concurrent uploads can never leave more than `cap`
    # photos. Two racing uploads may both be refused; the client retries.
    if cap is not None and await db.photos.count_documents({"session_id": sid, "is_deleted": False}) > cap:
        await db.photos.delete_one({"id": photo["id"]})
        await asyncio.to_thread(delete_object, path)
        raise HTTPException(429, f"Gallery limit reached: {cap} photos")
    return photo


async def save_analysis(doc: dict) -> dict:
    await db.analyses.insert_one(dict(doc))
    doc.pop("session_id", None)
    return with_photo_url(doc)


@api.post("/identify")
async def identify(file: UploadFile = File(...), sid: str = Depends(session_id), day: str = Depends(user_day)):
    """Colour-shortlist fallback for a web build without Firebase config."""
    clean = await read_upload(file)
    await reserve_scan(sid, day)
    try:
        colors = color_shortlist(clean.image)
        short = shortlist_minerals(colors)
        ranked = score_candidates(shortlist_candidates(short), CONFIDENCE_CAP)
        top = ranked["top"]
        aid = str(uuid.uuid4())
        photo = await store_photo(sid, clean, "web", aid, top["name"] if top else None, top["confidence"] if top else None)
        doc = {
            "id": aid, "session_id": sid, "day": day, "created_at": now_iso(),
            "photo_path": photo["storage_path"], "photo_id": photo["id"], "source": "web",
            "engine": "shortlist", "model": None, "photo_left_device": True, "bytes_sent": len(clean.data),
            **ranked,
            "color_shortlist": colors, "shortlist": short,
            "summary": "Ranked by measured colour only. Run the separating tests to confirm.", "observed": {},
        }
        return await save_analysis(doc)
    except BaseException:
        await release_scan(sid, day)
        raise


@api.post("/analyses")
async def record_hybrid_analysis(
    result: str = Form(...),
    file: Optional[UploadFile] = File(None),
    sid: str = Depends(session_id),
    day: str = Depends(user_day),
):
    """Store a scan whose model call already happened in the browser.

    The photo is stored only for cloud_vision. On-device and cloud-text ranks
    keep the JPEG in the browser, matching the iOS hybrid path.
    """
    try:
        body = HybridIn.model_validate_json(result)
    except Exception:
        raise HTTPException(400, "Invalid hybrid result")
    photo_left = body.engine == "cloud_vision"
    clean = await read_upload(file) if photo_left and file is not None else None

    cap = ON_DEVICE_CAP if body.engine == "on_device" else CONFIDENCE_CAP
    raw = [c.model_dump() for c in body.candidates]
    if body.engine == "shortlist" and not any(c["id"] in MINERAL_INDEX for c in raw):
        raw = shortlist_candidates([s.model_dump() for s in body.shortlist])
    ranked = score_candidates(raw, cap)
    top = ranked["top"]

    await reserve_scan(sid, day)
    try:
        aid = str(uuid.uuid4())
        photo_path, photo_id, bytes_sent = None, None, 0
        if clean is not None:
            photo = await store_photo(sid, clean, "web", aid, top["name"] if top else None, top["confidence"] if top else None)
            photo_path, photo_id, bytes_sent = photo["storage_path"], photo["id"], len(clean.data)
        doc = {
            "id": aid, "session_id": sid, "day": day, "created_at": now_iso(),
            "photo_path": photo_path, "photo_id": photo_id, "source": "web",
            "engine": body.engine, "model": body.model or None, "photo_left_device": photo_left, "bytes_sent": bytes_sent,
            **ranked,
            "color_shortlist": [c.model_dump() for c in body.color_shortlist],
            "shortlist": [s.model_dump() for s in body.shortlist],
            "summary": body.summary,
            "observed": {},
        }
        return await save_analysis(doc)
    except BaseException:
        await release_scan(sid, day)
        raise


@api.get("/analyses")
async def list_analyses(limit: int = Query(20, ge=1, le=100), sid: str = Depends(session_id)):
    docs = await db.analyses.find({"session_id": sid}, {"_id": 0, "session_id": 0}).sort("created_at", -1).to_list(limit)
    return [with_photo_url(d) for d in docs[:limit]]


@api.get("/analyses/{aid}")
async def get_analysis(aid: str, sid: str = Depends(session_id)):
    doc = await db.analyses.find_one({"id": aid, "session_id": sid}, {"_id": 0, "session_id": 0})
    if not doc:
        raise HTTPException(404, "Analysis not found")
    return with_photo_url(doc)


@api.post("/analyses/{aid}/bench-runs")
async def add_bench_run(aid: str, body: BenchRunIn, sid: str = Depends(session_id)):
    run = {**body.model_dump(), "id": str(uuid.uuid4()), "created_at": now_iso()}
    res = await db.analyses.update_one({"id": aid, "session_id": sid}, {"$push": {"bench_runs": {"$each": [run], "$slice": -20}}})
    if not res.matched_count:
        raise HTTPException(404, "Analysis not found")
    return run


async def attach_runs(records: list[dict], session: str) -> list[dict]:
    ids = list({r["analysis_id"] for r in records if r.get("analysis_id")})
    runs = {}
    if ids:
        q = {"id": {"$in": ids}, "session_id": session}
        runs = {a["id"]: a.get("bench_runs", []) async for a in db.analyses.find(q, {"_id": 0, "id": 1, "bench_runs": 1})}
    for r in records:
        r["bench_runs"] = list(reversed(runs.get(r.get("analysis_id"), [])))
    return records


async def records_out(records: list[dict], sid: str) -> list[dict]:
    for r in records:
        r.pop("_id", None)
        r.pop("session_id", None)
        with_photo_url(r)
    return await attach_runs(records, sid)


@api.get("/photos")
async def list_photos(source: Optional[Literal["iphone", "android", "web"]] = None, sid: str = Depends(session_id)):
    q = {"session_id": sid, "is_deleted": False}
    if source:
        q["source"] = source
    docs = await db.photos.find(q, {"_id": 0, "session_id": 0}).sort("created_at", -1).to_list(GALLERY_LIMIT)
    return [photo_out(p) for p in docs]


@api.post("/photos")
async def ingest_photo(file: UploadFile = File(...), source: Literal["iphone", "android", "web"] = Form("web"),
                       label: Optional[str] = Form(None, max_length=120), sid: str = Depends(session_id)):
    if await db.photos.count_documents({"session_id": sid, "is_deleted": False}) >= GALLERY_LIMIT:
        raise HTTPException(429, f"Gallery limit reached: {GALLERY_LIMIT} photos")
    clean = await read_upload(file)
    photo = await store_photo(sid, clean, source, label=label, cap=GALLERY_LIMIT)
    return photo_out(photo)


@api.delete("/photos/{pid}")
async def delete_photo(pid: str, sid: str = Depends(session_id)):
    """Delete the photo's bytes and detach it from the caller's records and analyses."""
    photo = await db.photos.find_one_and_update(
        {"id": pid, "session_id": sid, "is_deleted": False},
        {"$set": {"is_deleted": True, "deleted_at": now_iso()}},
        return_document=ReturnDocument.AFTER,
    )
    if not photo:
        raise HTTPException(404, "Photo not found")
    path = photo["storage_path"]
    await asyncio.to_thread(delete_object, path)
    detach = {"$set": {"photo_path": None, "photo_id": None}}
    await db.records.update_many({"session_id": sid, "photo_path": path}, detach)
    await db.analyses.update_many({"session_id": sid, "photo_path": path}, detach)
    return {"ok": True}


@api.get("/files/{path:path}")
async def get_file(path: str, exp: int = Query(...), sig: str = Query(..., max_length=128)):
    """A photo, through a signed URL from a photo_url or url field."""
    if not security.check_file_signature(file_url_secret(), path, exp, sig):
        raise HTTPException(403, "This photo link is invalid or has expired")
    rec = await db.photos.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0, "content_type": 1})
    if not rec:
        raise HTTPException(404, "File not found")
    try:
        data = await asyncio.to_thread(get_object, path)
    except (OSError, ValueError):
        raise HTTPException(404, "File not found")
    max_age = max(0, min(security.FILE_URL_WINDOW, exp - int(datetime.now(timezone.utc).timestamp())))
    return Response(content=data, media_type=rec.get("content_type") or "application/octet-stream",
                    headers={"Cache-Control": f"private, max-age={max_age}", "X-Content-Type-Options": "nosniff"})


@api.get("/records")
async def list_records(sid: str = Depends(session_id)):
    records = await db.records.find({"session_id": sid}, {"_id": 0, "session_id": 0}).sort("created_at", -1).to_list(SAVE_LIMIT)
    return await records_out(records[:SAVE_LIMIT], sid)


PUBLIC_FIELDS = ("id", "name", "mineral_id", "weight", "weight_unit", "form", "confirmed", "tags", "created_at")


async def live_photo(doc: dict) -> Optional[dict]:
    """The photo row behind a record, if it still exists."""
    if not doc.get("photo_path"):
        return None
    return await db.photos.find_one({"storage_path": doc["photo_path"], "session_id": doc.get("session_id"), "is_deleted": False},
                                    {"_id": 0, "storage_path": 1, "content_type": 1})


@api.get("/specimens/{token}")
async def public_specimen(token: str):
    """The read-only public view of a record its owner chose to share."""
    doc = await db.records.find_one({"share_token": token}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Specimen not found")
    out = {k: doc.get(k) for k in PUBLIC_FIELDS}
    if out.get("tags") is None:
        out["tags"] = []
    if doc.get("show_location") and doc.get("location"):
        out["location"] = doc["location"]
    out["has_photo"] = bool(await live_photo(doc))
    out["analysis_id"] = doc.get("analysis_id")
    out = (await attach_runs([out], doc.get("session_id")))[0]
    out.pop("analysis_id")
    return out


@api.get("/specimens/{token}/photo")
async def public_specimen_photo(token: str):
    doc = await db.records.find_one({"share_token": token}, {"_id": 0, "photo_path": 1, "session_id": 1})
    photo = await live_photo(doc) if doc else None
    if not photo:
        raise HTTPException(404, "Photo not found")
    try:
        data = await asyncio.to_thread(get_object, photo["storage_path"])
    except (OSError, ValueError):
        raise HTTPException(404, "Photo not found")
    # no-store: a revoked share must stop showing the photo at once.
    return Response(content=data, media_type=photo.get("content_type") or "application/octet-stream",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def clean_tags(tags):
    return list(dict.fromkeys(t.strip().lower()[:24] for t in tags if t.strip()))


# ---------- Geocoding (background) ----------
# Nominatim allows one request per second. Lookups run after the response is
# sent, one at a time per event loop, so no request waits on them.
GEOCODE_INTERVAL = 1.0
_geo_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def geo_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _geo_locks.get(loop)
    if lock is None:
        lock = _geo_locks[loop] = asyncio.Lock()
    return lock


def _nominatim(q: str):
    resp = requests.get("https://nominatim.openstreetmap.org/search", params={"q": q, "format": "json", "limit": 5},
                        headers={"User-Agent": "FieldBench/1.0 (mineral collection companion)"}, timeout=10)
    resp.raise_for_status()
    hits = [h for h in resp.json() if h.get("class") in ("place", "boundary", "natural", "landuse")]
    return {"lat": float(hits[0]["lat"]), "lng": float(hits[0]["lon"]), "label": hits[0].get("display_name", q)} if hits else None


async def geocode(location: str) -> dict:
    q = (location or "").strip().lower()
    empty = {"lat": None, "lng": None, "geo_label": None, "geo_q": location}
    if not q:
        return empty
    cached = await db.geocache.find_one({"q": q}, {"_id": 0})
    if cached is None:
        async with geo_lock():
            cached = await db.geocache.find_one({"q": q}, {"_id": 0})
            if cached is None:
                try:
                    hit = await asyncio.to_thread(_nominatim, q)
                except Exception as exc:
                    logger.error("geocode failed: %s", exc)
                    return {**empty, "geo_q": None}  # geo_q None: POST /records/geocode retries it
                finally:
                    await asyncio.sleep(GEOCODE_INTERVAL)
                cached = {"q": q, "hit": hit}
                await db.geocache.update_one({"q": q}, {"$set": cached}, upsert=True)
    hit = cached["hit"]
    return {"lat": hit["lat"], "lng": hit["lng"], "geo_label": hit["label"], "geo_q": location} if hit else empty


async def geocode_record(sid: str, rid: str, location: str) -> None:
    """Background task: place a record on the map once its location is looked up.

    Skips the write if the location changed meanwhile. A miss never clears a pin set by hand.
    """
    try:
        geo = await geocode(location)
        query = {"id": rid, "session_id": sid, "location": location}
        if geo["lat"] is None:
            query["geo_manual"] = {"$ne": True}
        await db.records.update_one(query, {"$set": {**geo, "geo_manual": False}})
    except Exception:
        logger.exception("geocode_record(%s) failed", rid)


async def geocode_many(sid: str, todo: list[dict]) -> None:
    for r in todo:
        await geocode_record(sid, r["id"], r["location"])


@api.post("/records/geocode")
async def geocode_records(background: BackgroundTasks, sid: str = Depends(session_id)):
    """Queue map lookups for records whose location has not been looked up yet."""
    rows = await db.records.find({"session_id": sid, "location": {"$nin": ["", None]}, "lat": None},
                                 {"_id": 0, "id": 1, "location": 1, "geo_q": 1}).to_list(SAVE_LIMIT)
    todo = [r for r in rows if r.get("geo_q") != r["location"]][:SAVE_LIMIT]
    if todo:
        background.add_task(geocode_many, sid, todo)
    return {"updated": 0, "queued": len(todo)}


async def resolve_photo(sid: str, photo_id: Optional[str], photo_path: Optional[str]) -> Optional[dict]:
    if photo_id:
        q = {"id": photo_id, "session_id": sid, "is_deleted": False}
    elif photo_path:
        q = {"storage_path": photo_path, "session_id": sid, "is_deleted": False}
    else:
        return None
    photo = await db.photos.find_one(q, {"_id": 0, "id": 1, "storage_path": 1})
    if not photo:
        raise HTTPException(400, "Unknown photo")
    return photo


@api.post("/records")
async def create_record(body: RecordIn, background: BackgroundTasks, sid: str = Depends(session_id)):
    if await db.records.count_documents({"session_id": sid}) >= SAVE_LIMIT:
        raise HTTPException(429, f"Limit reached: {SAVE_LIMIT} saved specimens")
    if body.mineral_id and body.mineral_id not in MINERAL_INDEX:
        raise HTTPException(400, "Unknown mineral")
    photo = await resolve_photo(sid, body.photo_id, body.photo_path)
    if body.analysis_id and not await db.analyses.find_one({"id": body.analysis_id, "session_id": sid}, {"_id": 0, "id": 1}):
        raise HTTPException(400, "Unknown analysis")
    doc = {**body.model_dump(exclude={"photo_id", "photo_path"}), "tags": clean_tags(body.tags),
           "photo_id": photo["id"] if photo else None, "photo_path": photo["storage_path"] if photo else None,
           "id": str(uuid.uuid4()), "session_id": sid, "source": "web", "created_at": now_iso(), "updated_at": now_iso(),
           "lat": None, "lng": None, "geo_label": None, "geo_q": None if body.location.strip() else body.location,
           "geo_manual": False}
    await db.records.insert_one(dict(doc))
    # Insert, then count: concurrent saves can never leave more than SAVE_LIMIT
    # records. Two racing saves of the last slot may both be refused.
    if await db.records.count_documents({"session_id": sid}) > SAVE_LIMIT:
        await db.records.delete_one({"id": doc["id"], "session_id": sid})
        raise HTTPException(429, f"Limit reached: {SAVE_LIMIT} saved specimens")
    if body.location.strip():
        background.add_task(geocode_record, sid, doc["id"], body.location)
    return (await records_out([doc], sid))[0]


RECORD_PROJECTION = {"_id": 0, "session_id": 0}


@api.patch("/records/{rid}")
async def update_record(rid: str, body: RecordPatch, background: BackgroundTasks, sid: str = Depends(session_id)):
    current = await db.records.find_one({"id": rid, "session_id": sid}, {"_id": 0, "id": 1, "location": 1, "geo_q": 1})
    if not current:
        raise HTTPException(404, "Record not found")
    changes = body.model_dump(exclude_unset=True)
    changes = {k: v for k, v in changes.items() if v is not None or k in ("weight", "mineral_id")}
    if "tags" in changes and changes["tags"] is not None:
        changes["tags"] = clean_tags(changes["tags"])
    if changes.get("mineral_id") and changes["mineral_id"] not in MINERAL_INDEX:
        raise HTTPException(400, "Unknown mineral")
    if ("lat" in changes) != ("lng" in changes):
        raise HTTPException(400, "lat and lng must be sent together")
    changes["updated_at"] = now_iso()
    lookup = None
    if "lat" in changes:
        changes.update(geo_label="Pinned by hand", geo_manual=True, geo_q=changes.get("location", current.get("location")))
    elif "location" in changes and (changes["location"] != current.get("location") or current.get("geo_q") != changes["location"]):
        lookup = changes["location"]
    doc = await db.records.find_one_and_update({"id": rid, "session_id": sid}, {"$set": changes},
                                               projection=RECORD_PROJECTION, return_document=ReturnDocument.AFTER)
    if not doc:
        raise HTTPException(404, "Record not found")
    if lookup is not None:
        background.add_task(geocode_record, sid, rid, lookup)
    return (await records_out([doc], sid))[0]


@api.post("/records/{rid}/share")
async def share_record(rid: str, body: Optional[ShareIn] = None, sid: str = Depends(session_id)):
    """Create (or keep) the record's public link. Location stays hidden unless show_location."""
    body = body or ShareIn()
    current = await db.records.find_one({"id": rid, "session_id": sid}, {"_id": 0, "id": 1, "share_token": 1, "shared_at": 1})
    if not current:
        raise HTTPException(404, "Record not found")
    token = current.get("share_token") or secrets.token_urlsafe(16)
    doc = await db.records.find_one_and_update(
        {"id": rid, "session_id": sid},
        {"$set": {"share_token": token, "show_location": body.show_location, "shared_at": current.get("shared_at") or now_iso()}},
        projection=RECORD_PROJECTION, return_document=ReturnDocument.AFTER)
    if not doc:
        raise HTTPException(404, "Record not found")
    return (await records_out([doc], sid))[0]


@api.delete("/records/{rid}/share")
async def unshare_record(rid: str, sid: str = Depends(session_id)):
    """Revoke the record's public link. Old links and label QR codes stop working."""
    doc = await db.records.find_one_and_update(
        {"id": rid, "session_id": sid},
        {"$unset": {"share_token": "", "show_location": "", "shared_at": ""}},
        projection=RECORD_PROJECTION, return_document=ReturnDocument.AFTER)
    if not doc:
        raise HTTPException(404, "Record not found")
    return (await records_out([doc], sid))[0]


@api.delete("/records/{rid}")
async def delete_record(rid: str, sid: str = Depends(session_id)):
    """Delete a record. Its share link dies with it; the photo stays in the gallery."""
    res = await db.records.delete_one({"id": rid, "session_id": sid})
    if not res.deleted_count:
        raise HTTPException(404, "Record not found")
    return {"ok": True}


@api.post("/session/claim")
async def claim_legacy_session(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    legacy: Optional[str] = Depends(session_header),
):
    """Move data saved under a pre-Firebase X-Session-Id to the signed-in user.

    Needs both a Firebase ID token and the old X-Session-Id. Holding the old id
    was already full access to that data, so moving it grants nothing new.
    """
    uid = await uid_from_bearer(creds)
    if not legacy or not UUID_RE.match(legacy):
        raise HTTPException(400, "Send the old session id in X-Session-Id")
    moved = {"analyses": 0, "photos": 0, "records": 0}
    if legacy != uid:
        for name in moved:
            res = await db[name].update_many({"session_id": legacy}, {"$set": {"session_id": uid}})
            moved[name] = res.modified_count
    return {"moved": moved}


app.include_router(api)
app.add_middleware(CORSMiddleware, allow_origins=cors_origins(), allow_credentials=False,
                   allow_methods=["GET", "POST", "PATCH", "DELETE"],
                   allow_headers=["Authorization", "Content-Type", "X-Session-Id", "X-Timezone"], max_age=600)
