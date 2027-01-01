"""Backoffice helpers: credential checks, CSRF, validation, test-send cooldown."""
from __future__ import annotations

import hmac
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

import notifications

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_LENGTH = 254
ALLOWED_TEMPLATES = ("welcome", "found_jobs")
TEST_SEND_COOLDOWN_SECONDS = 2.0
CSRF_SESSION_KEY = "csrf_token"
AUTH_SESSION_KEY = "backoffice_auth"
ANALYTICS_STATES = ("all", "active", "inactive", "confirmed", "unconfirmed")
ANALYTICS_PATH = "/backoffice/analytics"
MAX_ANALYTICS_QUERY_LENGTH = 254
MAX_ANALYTICS_PAGE = 1_000_000
MAX_NEXT_PATH_LENGTH = 2048

_PAGE_RE = re.compile(r"^[0-9]+$")

_cooldown_lock = threading.Lock()
_last_send_at: float | None = None


def _monotonic() -> float:
    return time.monotonic()


def reset_cooldown() -> None:
    global _last_send_at
    with _cooldown_lock:
        _last_send_at = None


def acquire_send_slot(seconds: float = TEST_SEND_COOLDOWN_SECONDS) -> bool:
    """Reserve the global test-send slot; False while still cooling down."""
    global _last_send_at
    now = _monotonic()
    with _cooldown_lock:
        if _last_send_at is not None and (now - _last_send_at) < seconds:
            return False
        _last_send_at = now
        return True


def normalize_email(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def is_valid_email(value) -> bool:
    if not isinstance(value, str):
        return False
    email = value.strip()
    if not email or len(email) > MAX_EMAIL_LENGTH:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in email):
        return False
    if "," in email or ";" in email:
        return False
    return _EMAIL_RE.fullmatch(email) is not None


def check_password(candidate, expected) -> bool:
    if not isinstance(candidate, str) or not isinstance(expected, str) or not expected:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def ensure_csrf_token(sess) -> str:
    token = sess.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        sess[CSRF_SESSION_KEY] = token
    return token


def rotate_csrf_token(sess) -> str:
    token = secrets.token_urlsafe(32)
    sess[CSRF_SESSION_KEY] = token
    return token


def validate_csrf(sess, token) -> bool:
    expected = sess.get(CSRF_SESSION_KEY)
    if not expected or not token or not isinstance(token, str):
        return False
    return hmac.compare_digest(str(expected).encode("utf-8"), token.encode("utf-8"))


def is_same_origin(request) -> bool:
    """Host-based Origin/Referer check, only when the browser sends one."""
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
        return True
    try:
        parsed = urlsplit(source)
    except ValueError:
        return False
    if not parsed.netloc:
        return False
    return parsed.netloc.lower() == request.host.lower()


def normalize_analytics_query(value) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch for ch in value if ch.isprintable())
    cleaned = cleaned.strip()[:MAX_ANALYTICS_QUERY_LENGTH].strip()
    return cleaned


def normalize_analytics_state(value) -> str:
    if not isinstance(value, str):
        return "all"
    candidate = value.strip().lower()
    return candidate if candidate in ANALYTICS_STATES else "all"


def parse_page(value) -> int:
    if not isinstance(value, str):
        return 1
    candidate = value.strip()
    if not candidate or _PAGE_RE.fullmatch(candidate) is None:
        return 1
    number = int(candidate)
    if number < 1 or number > MAX_ANALYTICS_PAGE:
        return 1
    return number


def parse_active_target(value):
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    if candidate == "true":
        return True
    if candidate == "false":
        return False
    return None


def safe_analytics_next(value, default=ANALYTICS_PATH) -> str:
    if not isinstance(value, str):
        return default
    if not (1 <= len(value) <= MAX_NEXT_PATH_LENGTH):
        return default
    if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in value):
        return default
    if "\\" in value or "#" in value:
        return default
    if not value.startswith("/") or value.startswith("//"):
        return default
    try:
        parts = urlsplit(value)
    except ValueError:
        return default
    if parts.scheme or parts.netloc or parts.fragment:
        return default
    if parts.path != ANALYTICS_PATH:
        return default
    return value


def dispatch_test_email(template: str, recipient: str) -> bool:
    if template == "welcome":
        return notifications.send_test_welcome(recipient)
    if template == "found_jobs":
        return notifications.send_test_found_jobs(recipient)
    raise ValueError("Unknown template")
