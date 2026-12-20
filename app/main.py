"""FastAPI server, routes, and per-session rate limiting for Tiffinly support."""

from __future__ import annotations

from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.admin_auth import (
    ADMIN_COOKIE_NAME,
    check_login_lockout,
    clear_failed_attempts,
    client_key,
    create_session_token,
    is_admin_authenticated,
    record_failed_attempt,
    require_admin,
    verify_admin_pin,
)
from app.config import Settings, get_settings
from app.db import get_admin_stats, get_recent_events, get_recent_handoffs, init_db, log_chat, reset_admin_data
from app.handoff import create_handoff
from app.llm import LLMService
from app.pipeline import handle_message
from app.schemas import (
    AdminLoginRequest,
    AdminSessionStatus,
    AdminStats,
    ChatRequest,
    ChatResponse,
    HandoffRequest,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Sliding-window in-memory per-session rate limiter (timestamps in monotonic seconds)
_SESSION_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_LLM_SERVICE: LLMService | None = None
_ENV_MTIME: float | None = None


def _sync_settings_from_env() -> Settings:
    """Clear cached settings when .env changes on disk and return current Settings."""
    global _LLM_SERVICE, _ENV_MTIME
    env_file = Path(".env")
    mtime = env_file.stat().st_mtime if env_file.exists() else None
    if mtime != _ENV_MTIME:
        if hasattr(get_settings, "cache_clear"):
            get_settings.cache_clear()
        _LLM_SERVICE = None
        _ENV_MTIME = mtime
    return get_settings()


def get_llm_service() -> LLMService:
    """Return shared LLMService singleton, reloading if .env changed on disk."""
    global _LLM_SERVICE
    cfg = _sync_settings_from_env()
    if _LLM_SERVICE is None:
        _LLM_SERVICE = LLMService(settings=cfg)
    return _LLM_SERVICE


def _check_rate_limit(session_id: str, limit_per_minute: int) -> None:
    now = time.monotonic()
    window = _SESSION_BUCKETS[session_id]
    cutoff = now - 60.0
    while window and window[0] < cutoff:
        window.popleft()
    if len(window) >= limit_per_minute:
        raise HTTPException(
            status_code=429,
            detail="Too many messages in one minute. Wait a moment before sending another message.",
        )
    window.append(now)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema on startup."""
    init_db(get_settings().db_path)
    yield


app = FastAPI(title="Tiffinly Support Desk", version="1.0.0", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_home() -> FileResponse:
    """Serve the customer support chat UI."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/admin")
def serve_admin() -> FileResponse:
    """Serve the support metrics admin page."""
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/health")
def health_check() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(payload: ChatRequest) -> ChatResponse:
    """Handle one customer message through the guardrailed RAG pipeline."""
    svc = get_llm_service()
    cfg = get_settings()
    _check_rate_limit(payload.session_id, cfg.rate_limit_per_minute)
    return handle_message(
        session_id=payload.session_id,
        message=payload.message,
        llm_service=svc,
        settings=cfg,
    )


@app.post("/handoff", response_model=ChatResponse)
def handoff_endpoint(payload: HandoffRequest) -> ChatResponse:
    """Handle explicit 'Talk to a person' escalation from the UI."""
    start_ts = time.perf_counter()
    svc = get_llm_service()
    cfg = get_settings()
    _check_rate_limit(payload.session_id, cfg.rate_limit_per_minute)
    handoff_info, meta = create_handoff(
        session_id=payload.session_id,
        reason=payload.reason,
        latest_user_masked="",
        retrieved_chunks=[],
        llm_service=svc,
        settings=cfg,
    )
    answer = (
        f"I am passing your request to a Tiffinly support specialist (Ticket {handoff_info.ticket_id}). "
        f"A person will reply within {cfg.handoff_response_hours} hours."
    )
    latency_ms = int((time.perf_counter() - start_ts) * 1000)
    log_chat(
        session_id=payload.session_id,
        user_message_masked="[Clicked Talk to a person]",
        status="handoff",
        refusal_reason=None,
        top_similarity=0.0,
        sources=[],
        latency_ms=latency_ms,
        llm_calls=meta.llm_calls,
        cache_hit=meta.cache_hit,
        bot_reply_masked=answer,
        db_path=cfg.db_path,
    )
    return ChatResponse(
        status="handoff",
        answer=answer,
        sources=[],
        refusal_reason=None,
        handoff=handoff_info,
        latency_ms=latency_ms,
    )


@app.get("/admin/session", response_model=AdminSessionStatus)
def admin_session_status(request: Request) -> AdminSessionStatus:
    """Check whether the browser holds a valid signed admin session cookie."""
    cfg = _sync_settings_from_env()
    return AdminSessionStatus(
        authenticated=is_admin_authenticated(request, cfg),
        demo_pin=cfg.admin_pin if cfg.showcase_show_pin else None,
    )


@app.post("/admin/login", response_model=AdminSessionStatus)
def admin_login(payload: AdminLoginRequest, request: Request, response: Response) -> AdminSessionStatus:
    """Verify the 6-digit numeric passcode and issue a signed HttpOnly cookie."""
    cfg = _sync_settings_from_env()
    key = client_key(request)
    check_login_lockout(key, cfg)

    if not verify_admin_pin(payload.pin, cfg):
        remaining = record_failed_attempt(key, cfg)
        if remaining == 0:
            raise HTTPException(
                status_code=429,
                detail=f"Incorrect passcode. Too many failed attempts — wait {cfg.admin_lockout_seconds} seconds.",
                headers={"Retry-After": str(cfg.admin_lockout_seconds)},
            )
        raise HTTPException(
            status_code=401,
            detail=f"Incorrect 6-digit passcode. {remaining} attempt{'s' if remaining != 1 else ''} remaining.",
        )

    clear_failed_attempts(key)
    token = create_session_token(cfg)
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=token,
        max_age=cfg.admin_session_ttl_seconds,
        httponly=True,
        samesite="none" if is_https else "lax",
        path="/",
        secure=is_https,
    )
    return AdminSessionStatus(authenticated=True)


@app.post("/admin/logout", response_model=AdminSessionStatus)
def admin_logout(request: Request, response: Response) -> AdminSessionStatus:
    """Clear the admin session cookie and re-lock the dashboard."""
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    response.delete_cookie(
        key=ADMIN_COOKIE_NAME,
        path="/",
        samesite="none" if is_https else "lax",
        secure=is_https,
    )
    return AdminSessionStatus(authenticated=False)


@app.get("/admin/stats", response_model=AdminStats, dependencies=[Depends(require_admin)])
def admin_stats() -> AdminStats:
    """Return aggregated metrics from SQLite."""
    return get_admin_stats(_sync_settings_from_env().db_path)


@app.get("/admin/handoffs", dependencies=[Depends(require_admin)])
def admin_recent_handoffs() -> list[dict]:
    """Return the latest 10 handoff records for inspection."""
    return get_recent_handoffs(limit=10, db_path=_sync_settings_from_env().db_path)


@app.get("/admin/events", dependencies=[Depends(require_admin)])
def admin_recent_events() -> list[dict]:
    """Return the latest 20 internal system and guardrail events for admin inspection."""
    return get_recent_events(limit=20, db_path=_sync_settings_from_env().db_path)


@app.post("/admin/reset", response_model=AdminStats, dependencies=[Depends(require_admin)])
def admin_reset_stats() -> AdminStats:
    """Clear all SQLite stats, handoffs, and events and return zeroed metrics."""
    db_path = _sync_settings_from_env().db_path
    reset_admin_data(db_path=db_path)
    return get_admin_stats(db_path)
