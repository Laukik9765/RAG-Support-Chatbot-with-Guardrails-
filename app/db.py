"""SQLite storage setup and query helpers for chats, handoffs, and guardrail events."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.config import get_settings
from app.schemas import AdminStats, SourceCitation


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_settings().db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Create chats, handoffs, and events tables if they do not exist."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                user_message_masked TEXT NOT NULL,
                status TEXT NOT NULL,
                refusal_reason TEXT,
                top_similarity REAL NOT NULL,
                sources_json TEXT NOT NULL,
                latency_ms INTEGER NOT NULL,
                llm_calls INTEGER NOT NULL,
                cache_hit INTEGER NOT NULL,
                bot_reply_masked TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS handoffs (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                reason TEXT NOT NULL,
                summary TEXT NOT NULL,
                transcript_masked TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                type TEXT NOT NULL,
                detail TEXT NOT NULL
            )
            """
        )
        conn.commit()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_chat(
    *,
    session_id: str,
    user_message_masked: str,
    status: str,
    refusal_reason: str | None,
    top_similarity: float,
    sources: list[SourceCitation],
    latency_ms: int,
    llm_calls: int,
    cache_hit: bool,
    bot_reply_masked: str = "",
    db_path: Path | None = None,
) -> int:
    """Insert a chat turn record and return its row ID."""
    init_db(db_path)
    sources_json = json.dumps([s.model_dump() for s in sources], ensure_ascii=False)
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO chats (
                session_id, ts, user_message_masked, status, refusal_reason,
                top_similarity, sources_json, latency_ms, llm_calls, cache_hit, bot_reply_masked
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                _utc_now(),
                user_message_masked,
                status,
                refusal_reason,
                float(top_similarity),
                sources_json,
                int(latency_ms),
                int(llm_calls),
                1 if cache_hit else 0,
                bot_reply_masked,
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)


def log_handoff(
    *,
    ticket_id: str,
    session_id: str,
    reason: str,
    summary: str,
    transcript_masked: str,
    db_path: Path | None = None,
) -> None:
    """Insert a human handoff record."""
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO handoffs (id, session_id, ts, reason, summary, transcript_masked)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ticket_id, session_id, _utc_now(), reason, summary, transcript_masked),
        )
        conn.commit()


def log_event(event_type: str, detail: str, db_path: Path | None = None) -> None:
    """Insert a system/guardrail event ('unsafe_output', 'injection_blocked', 'llm_error', 'fallback_used')."""
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO events (ts, type, detail) VALUES (?, ?, ?)",
            (_utc_now(), event_type, detail[:2000]),
        )
        conn.commit()


def get_session_turns(session_id: str, limit: int = 10, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return recent masked chat turns for a session in chronological order."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT user_message_masked, status, refusal_reason, bot_reply_masked, ts
            FROM chats
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def get_admin_stats(db_path: Path | None = None) -> AdminStats:
    """Compute summary metrics from chats, handoffs, and events tables."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_chats,
                SUM(CASE WHEN status = 'answered' THEN 1 ELSE 0 END) AS answered_count,
                SUM(CASE WHEN status = 'refused' THEN 1 ELSE 0 END) AS refused_count,
                SUM(CASE WHEN status = 'handoff' THEN 1 ELSE 0 END) AS handoff_count,
                AVG(latency_ms) AS avg_latency_ms,
                AVG(cache_hit) AS cache_hit_rate
            FROM chats
            """
        ).fetchone()

        event_rows = conn.execute(
            "SELECT type, COUNT(*) AS cnt FROM events GROUP BY type"
        ).fetchall()

    events = {r["type"]: int(r["cnt"]) for r in event_rows}
    total = int(row["total_chats"] or 0)
    handoff_cnt = int(row["handoff_count"] or 0)
    return AdminStats(
        total_chats=total,
        answered_count=int(row["answered_count"] or 0),
        refused_count=int(row["refused_count"] or 0),
        handoff_count=handoff_cnt,
        handoff_rate=round(handoff_cnt / total, 4) if total else 0.0,
        unsafe_outputs_blocked=events.get("unsafe_output", 0),
        injections_blocked=events.get("injection_blocked", 0),
        llm_errors=events.get("llm_error", 0),
        fallback_used=events.get("fallback_used", 0),
        avg_latency_ms=round(float(row["avg_latency_ms"] or 0.0), 1),
        cache_hit_rate=round(float(row["cache_hit_rate"] or 0.0), 4),
    )


def get_recent_handoffs(limit: int = 10, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return recent handoff tickets for the admin view."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, session_id, ts, reason, summary, transcript_masked FROM handoffs ORDER BY ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_recent_events(limit: int = 20, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Return recent system, LLM, and guardrail events for the admin view."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, ts, type, detail FROM events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def reset_admin_data(db_path: Path | None = None) -> None:
    """Clear all logged chats, handoffs, and events from SQLite."""
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM chats")
        conn.execute("DELETE FROM handoffs")
        conn.execute("DELETE FROM events")
        conn.commit()
