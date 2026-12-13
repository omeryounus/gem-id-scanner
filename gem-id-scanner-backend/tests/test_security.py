from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

from security import (
    FILE_URL_WINDOW,
    check_file_signature,
    day_for,
    file_expiry,
    resolve_timezone,
    signed_file_url,
    user_dir,
)

SECRET = b"s" * 32
PATH = "field-bench/uploads/abc/photo.jpg"


def parse(url):
    u = urlparse(url)
    q = parse_qs(u.query)
    return unquote(u.path[len("/api/files/"):]), int(q["exp"][0]), q["sig"][0]


def test_signed_url_round_trip():
    now = 1_700_000_123
    path, exp, sig = parse(signed_file_url(SECRET, PATH, now))
    assert path == PATH
    assert FILE_URL_WINDOW <= exp - now <= 2 * FILE_URL_WINDOW
    assert check_file_signature(SECRET, path, exp, sig, now)
    # Stable for the whole hour, so caches can reuse it.
    assert signed_file_url(SECRET, PATH, now) == signed_file_url(SECRET, PATH, now + 60)


def test_signed_url_expired():
    now = 1_700_000_123
    _, exp, sig = parse(signed_file_url(SECRET, PATH, now))
    assert not check_file_signature(SECRET, PATH, exp, sig, exp + 1)


def test_signed_url_tampered():
    now = 1_700_000_123
    _, exp, sig = parse(signed_file_url(SECRET, PATH, now))
    assert not check_file_signature(SECRET, PATH, exp, "0" * len(sig), now)
    assert not check_file_signature(SECRET, PATH.replace("abc", "abd"), exp, sig, now)
    assert not check_file_signature(SECRET, PATH, exp + FILE_URL_WINDOW, sig, now)
    assert not check_file_signature(b"t" * 32, PATH, exp, sig, now)


def test_far_future_expiry_rejected():
    from security import file_signature
    now = 1_700_000_000
    exp = now + 365 * 24 * 3600
    assert not check_file_signature(SECRET, PATH, exp, file_signature(SECRET, PATH, exp), now)
    assert file_expiry(now) > now


def test_resolve_timezone():
    assert resolve_timezone(None) is timezone.utc
    assert resolve_timezone("") is timezone.utc
    assert resolve_timezone("Not/AZone") is timezone.utc
    assert resolve_timezone("../../etc/passwd") is timezone.utc
    assert resolve_timezone("/etc/localtime") is timezone.utc
    assert resolve_timezone("A" * 80) is timezone.utc
    assert str(resolve_timezone("America/Vancouver")) == "America/Vancouver"


def test_day_for_depends_on_zone():
    instant = datetime(2026, 3, 10, 11, 30, tzinfo=timezone.utc)
    assert day_for(timezone.utc, instant) == "2026-03-10"
    assert day_for(resolve_timezone("Pacific/Kiritimati"), instant) == "2026-03-11"  # UTC+14
    assert day_for(resolve_timezone("Etc/GMT+12"), instant) == "2026-03-09"  # UTC-12
    late = datetime(2026, 3, 10, 23, 30, tzinfo=timezone.utc)
    assert day_for(resolve_timezone("Asia/Tokyo"), late) == "2026-03-11"
    assert day_for(resolve_timezone("America/Vancouver"), late) == "2026-03-10"


def test_user_dir_hides_uid():
    d = user_dir("firebase-uid-123")
    assert d == user_dir("firebase-uid-123") and len(d) == 32
    assert "firebase" not in d and d != user_dir("firebase-uid-124")
