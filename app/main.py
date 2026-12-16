"""FastAPI server, routes, and per-session rate limiting for Tiffinly support."""

from __future__ import annotations

from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import get_admin_stats, get_recent_handoffs, init_db, log_chat
from app.handoff import create_handoff
from app.llm import LLMService
from app.pipeline import handle_message
from app.schemas import AdminStats, ChatRequest, ChatResponse, HandoffRequest

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Sliding-window in-memory per-session rate limiter (timestamps in monotonic seconds)
_SESSION_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_LLM_SERVICE: LLMService | None = None
_ENV_MTIME: float | None = None


def get_llm_service() -> LLMService:
    """Return shared LLMService singleton, reloading if .env changed on disk."""
    global _LLM_SERVICE, _ENV_MTIME
    env_file = Path(".env")
    mtime = env_file.stat().st_mtime if env_file.exists() else None
    if _LLM_SERVICE is None or mtime != _ENV_MTIME:
        if hasattr(get_settings, "cache_clear"):
            get_settings.cache_clear()
        _LLM_SERVICE = LLMService(settings=get_settings())
        _ENV_MTIME = mtime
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
        f"I am passing this chat to a Tiffinly support specialist (Ticket {handoff_info.ticket_id}). "
        f"A person will reply within {cfg.handoff_response_hours} hours.\n\n"
        f"Summary passed to the team (let me know if anything needs correction):\n{handoff_info.summary}"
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


@app.get("/admin/stats", response_model=AdminStats)
def admin_stats() -> AdminStats:
    """Return aggregated metrics from SQLite."""
    return get_admin_stats(get_settings().db_path)


@app.get("/admin/handoffs")
def admin_recent_handoffs() -> list[dict]:
    """Return the latest 10 handoff records for inspection."""
    return get_recent_handoffs(limit=10, db_path=get_settings().db_path)
