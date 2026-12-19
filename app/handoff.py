"""Human handoff summary generation and SQLite persistence."""

from __future__ import annotations

from pathlib import Path
import uuid

from app.config import Settings, get_settings
from app.db import get_session_turns, log_event, log_handoff
from app.guardrails import mask_user_pii, scan_output_pii
from app.llm import LLMCallMeta, LLMService, LLMUnavailableError
from app.prompts import HANDOFF_SUMMARY_PROMPT
from app.schemas import Chunk, HandoffInfo


def _format_transcript(session_id: str, latest_user_masked: str, db_path: Path | None) -> str:
    turns = get_session_turns(session_id, limit=8, db_path=db_path)
    lines: list[str] = []
    for turn in turns:
        lines.append(f"Customer: {turn['user_message_masked']}")
        if turn.get("bot_reply_masked"):
            lines.append(f"Assistant ({turn['status']}): {turn['bot_reply_masked']}")
    if latest_user_masked and (not turns or turns[-1]["user_message_masked"] != latest_user_masked):
        lines.append(f"Customer: {latest_user_masked}")
    return "\n".join(lines) if lines else "Customer: [Requested human support]"


def _deterministic_summary(latest_user_masked: str, reason: str, chunks: list[Chunk]) -> str:
    article_titles = ", ".join(dict.fromkeys(c.title for c in chunks[:2])) or "none matched"
    topic = latest_user_masked[:160] if latest_user_masked else "Direct request for a support specialist"
    return (
        f"Customer request: {topic}\n"
        f"What was tried: Searched Tiffinly help center (top articles: {article_titles}).\n"
        f"Escalation reason: {reason}.\n"
        f"Customer mood: Neutral / awaiting assistance."
    )


def create_handoff(
    *,
    session_id: str,
    reason: str,
    latest_user_masked: str,
    retrieved_chunks: list[Chunk],
    llm_service: LLMService,
    settings: Settings | None = None,
    use_cache: bool = True,
) -> tuple[HandoffInfo, LLMCallMeta]:
    """Generate a masked handoff summary, persist to SQLite, and return ticket info."""
    cfg = settings or get_settings()
    transcript_masked = _format_transcript(session_id, latest_user_masked, cfg.db_path)
    meta = LLMCallMeta()

    summary_input = (
        f"ESCALATION_REASON: {reason}\n"
        f"TOP_ARTICLES_CHECKED: {', '.join(dict.fromkeys(c.title for c in retrieved_chunks[:3])) or 'None'}\n"
        f"TRANSCRIPT:\n{transcript_masked}"
    )

    try:
        summary_text, call_meta = llm_service.call_text(
            HANDOFF_SUMMARY_PROMPT,
            summary_input,
            use_cache=use_cache,
        )
        meta = call_meta
        for ev_type, ev_detail in meta.error_events:
            log_event(ev_type, ev_detail, db_path=cfg.db_path)
    except LLMUnavailableError as exc:
        log_event("llm_error", f"Handoff summary fallback used: {exc}", db_path=cfg.db_path)
        summary_text = _deterministic_summary(latest_user_masked, reason, retrieved_chunks)

    # Ensure summary itself does not contain unmasked PII
    summary_text, _ = mask_user_pii(summary_text)
    if scan_output_pii(summary_text).has_pii:
        summary_text = _deterministic_summary(latest_user_masked, reason, retrieved_chunks)

    ticket_id = f"TFN-{uuid.uuid4().hex[:6].upper()}"
    log_handoff(
        ticket_id=ticket_id,
        session_id=session_id,
        reason=reason,
        summary=summary_text,
        transcript_masked=transcript_masked,
        db_path=cfg.db_path,
    )
    # Keep internal triage summary in SQLite for /admin only; return only ticket reference to customer
    return HandoffInfo(ticket_id=ticket_id, summary=None), meta
