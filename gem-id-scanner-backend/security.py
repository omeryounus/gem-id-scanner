"""Signed photo URLs and the per-user calendar day. Pure helpers, no FastAPI."""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import datetime, timezone, tzinfo
from typing import Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# A signed URL stays the same for a whole clock hour, so browsers and React
# Query can reuse it, and it stops working one to two hours after it was made.
FILE_URL_WINDOW = 3600


def file_signature(secret: bytes, path: str, exp: int) -> str:
    return hmac.new(secret, f"{path}\n{exp}".encode(), hashlib.sha256).hexdigest()


def file_expiry(now: Optional[float] = None) -> int:
    now = int(time.time() if now is None else now)
    return (now // FILE_URL_WINDOW + 2) * FILE_URL_WINDOW


def signed_file_url(secret: bytes, path: str, now: Optional[float] = None) -> str:
    """Relative URL for GET /api/files/{path}, valid for one to two hours."""
    exp = file_expiry(now)
    return f"/api/files/{quote(path)}?exp={exp}&sig={file_signature(secret, path, exp)}"


def check_file_signature(secret: bytes, path: str, exp: int, sig: str, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    if exp < now or exp > now + 3 * FILE_URL_WINDOW:
        return False
    return hmac.compare_digest(file_signature(secret, path, exp), (sig or "").lower())


_TZ_RE = re.compile(r"^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*$")


def resolve_timezone(name: Optional[str]) -> tzinfo:
    """An IANA zone from the X-Timezone header, or UTC for a missing or bad value."""
    name = (name or "").strip()
    if not name or len(name) > 64 or not _TZ_RE.match(name):
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return timezone.utc


def day_for(tz: tzinfo, now: Optional[datetime] = None) -> str:
    """The calendar day (YYYY-MM-DD) in ``tz`` at ``now`` (default: the current time)."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(tz).strftime("%Y-%m-%d")


def user_dir(sid: str) -> str:
    """Storage folder for a user. A hash, so photo URLs never reveal the uid."""
    return hashlib.sha256(sid.encode()).hexdigest()[:32]
