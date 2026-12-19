"""Admin dashboard authentication: 6-digit numeric PIN check, lockout, and signed HttpOnly cookies."""

from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request

from app.config import Settings, get_settings

ADMIN_COOKIE_NAME = "tiffinly_admin_session"
_EPHEMERAL_SECRET = secrets.token_hex(32)

# Track failed login timestamps per client host for brute-force protection
_FAILED_ATTEMPTS: dict[str, deque[float]] = defaultdict(deque)


def _signing_key(cfg: Settings) -> bytes:
    secret = cfg.admin_session_secret.strip() or _EPHEMERAL_SECRET
    return secret.encode("utf-8")


def validate_pin_format(pin: str) -> bool:
    """Return True if pin is strictly 6 ASCII digits."""
    return len(pin) == 6 and pin.isascii() and pin.isdigit()


def verify_admin_pin(submitted_pin: str, cfg: Settings) -> bool:
    """Constant-time verification of the 6-digit numeric admin passcode."""
    expected = cfg.admin_pin.strip()
    if not validate_pin_format(submitted_pin) or not validate_pin_format(expected):
        return False
    return hmac.compare_digest(submitted_pin, expected)


def create_session_token(cfg: Settings, now: int | None = None) -> str:
    """Create an HMAC-SHA256 signed admin session token valid for admin_session_ttl_seconds."""
    issued_at = int(time.time()) if now is None else int(now)
    expires_at = issued_at + max(60, cfg.admin_session_ttl_seconds)
    nonce = secrets.token_hex(12)
    payload = f"admin.{expires_at}.{nonce}"
    sig = hmac.new(_signing_key(cfg), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: str | None, cfg: Settings, now: int | None = None) -> bool:
    """Verify token signature and expiration timestamp."""
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "admin":
        return False
    _, exp_str, nonce, sig = parts
    if not exp_str.isdigit() or not nonce or not sig:
        return False
    payload = f"admin.{exp_str}.{nonce}"
    expected_sig = hmac.new(_signing_key(cfg), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    current_ts = int(time.time()) if now is None else int(now)
    return current_ts < int(exp_str)


def client_key(request: Request) -> str:
    """Derive a rate-limit key from the client IP."""
    return request.client.host if request.client else "unknown"


def _prune_attempts(key: str, window_seconds: int, now: float) -> deque[float]:
    attempts = _FAILED_ATTEMPTS[key]
    cutoff = now - float(window_seconds)
    while attempts and attempts[0] < cutoff:
        attempts.popleft()
    return attempts


def check_login_lockout(key: str, cfg: Settings) -> None:
    """Raise HTTP 429 if this client exceeded max failed attempts inside the lockout window."""
    now = time.monotonic()
    attempts = _prune_attempts(key, cfg.admin_lockout_seconds, now)
    if len(attempts) >= cfg.admin_max_login_attempts:
        retry_after = max(1, int(cfg.admin_lockout_seconds - (now - attempts[0])))
        raise HTTPException(
            status_code=429,
            detail=f"Too many incorrect passcode attempts. Wait {retry_after} seconds before trying again.",
            headers={"Retry-After": str(retry_after)},
        )


def record_failed_attempt(key: str, cfg: Settings) -> int:
    """Record a failed attempt and return how many attempts remain before lockout."""
    now = time.monotonic()
    attempts = _prune_attempts(key, cfg.admin_lockout_seconds, now)
    attempts.append(now)
    return max(0, cfg.admin_max_login_attempts - len(attempts))


def clear_failed_attempts(key: str) -> None:
    """Reset failed attempt counter after a valid login."""
    _FAILED_ATTEMPTS.pop(key, None)


def is_admin_authenticated(request: Request, cfg: Settings | None = None) -> bool:
    """Return True if the request carries a valid signed admin session cookie."""
    settings = cfg or get_settings()
    token = request.cookies.get(ADMIN_COOKIE_NAME)
    return verify_session_token(token, settings)


def require_admin(request: Request) -> None:
    """FastAPI dependency protecting sensitive admin data routes."""
    if not is_admin_authenticated(request):
        raise HTTPException(
            status_code=401,
            detail="Admin passcode required. Unlock the admin panel first.",
        )
