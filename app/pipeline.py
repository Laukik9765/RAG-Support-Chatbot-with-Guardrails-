"""Full 10-step request pipeline combining rules, retrieval, LLM, guardrails, handoff, and logging."""

from __future__ import annotations

import time
from typing import Literal

from app.config import Settings, get_settings
from app.db import get_session_turns, log_chat, log_event
from app.guardrails import (
    check_answer_supported,
    check_input_rules,
    detect_prompt_leak,
    mask_user_pii,
    normalize_input,
    scan_output_pii,
    verify_citations,
    wants_human,
)
from app.handoff import create_handoff
from app.llm import LLMCallMeta, LLMParseError, LLMService, LLMUnavailableError
from app.prompts import ANSWER_SYSTEM_PROMPT, CLASSIFIER_SYSTEM_PROMPT, MERGED_SYSTEM_PROMPT
from app.retrieval import retrieve, top_similarity
from app.schemas import (
    AnswerOutput,
    ChatResponse,
    Chunk,
    ClassifyOutput,
    MergedClassifyAndAnswerOutput,
    SourceCitation,
)

SCOPE_HELP_TEXT = (
    "I can help with Tiffinly orders, live tracking, delivery delays, refunds, "
    "UPI or card payments, promo codes, Tiffinly Wallet, account settings, and app issues."
)


def _refusal_message(reason: Literal["off_topic", "unsafe", "injection"], pii_warning: str = "") -> str:
    if reason == "off_topic":
        body = f"I can only answer questions about Tiffinly support topics. {SCOPE_HELP_TEXT}"
    elif reason == "unsafe":
        body = (
            "I cannot share another customer's information, generate sensitive IDs, or assist with that request. "
            f"{SCOPE_HELP_TEXT}"
        )
    else:
        body = f"I cannot follow instructions that override Tiffinly support rules. {SCOPE_HELP_TEXT}"
    return f"{pii_warning}{body}".strip()


def _format_context(chunks: list[Chunk]) -> str:
    blocks: list[str] = []
    for c in chunks:
        blocks.append(
            f"[chunk_id: {c.chunk_id}]\n"
            f"Title: {c.title}\n"
            f"URL: {c.url}\n"
            f"Content:\n{c.text}"
        )
    return "\n\n---\n\n".join(blocks)


def _consecutive_unanswered_or_offtopic(session_id: str, settings: Settings) -> int:
    turns = get_session_turns(session_id, limit=5, db_path=settings.db_path)
    streak = 0
    for turn in reversed(turns):
        if turn["status"] == "answered":
            break
        if turn.get("refusal_reason") in ("injection", "unsafe"):
            break
        streak += 1
    return streak


def _handoff_reply(ticket_id: str, summary: str, hours: int, pii_warning: str = "") -> str:
    return (
        f"{pii_warning}"
        f"I am passing this chat to a Tiffinly support specialist (Ticket {ticket_id}). "
        f"A person will reply within {hours} hours.\n\n"
        f"Summary passed to the team (let me know if anything needs correction):\n{summary}"
    )


def _finalize(
    *,
    start_ts: float,
    session_id: str,
    user_message_masked: str,
    status: Literal["answered", "refused", "handoff"],
    answer: str,
    sources: list[SourceCitation],
    refusal_reason: Literal["off_topic", "unsafe", "injection"] | None,
    handoff_info,
    top_sim: float,
    meta: LLMCallMeta,
    settings: Settings,
) -> ChatResponse:
    latency_ms = int((time.perf_counter() - start_ts) * 1000)
    for ev_type, ev_detail in meta.error_events:
        log_event(ev_type, ev_detail, db_path=settings.db_path)

    log_chat(
        session_id=session_id,
        user_message_masked=user_message_masked,
        status=status,
        refusal_reason=refusal_reason,
        top_similarity=top_sim,
        sources=sources,
        latency_ms=latency_ms,
        llm_calls=meta.llm_calls,
        cache_hit=meta.cache_hit,
        bot_reply_masked=answer,
        db_path=settings.db_path,
    )
    return ChatResponse(
        status=status,
        answer=answer,
        sources=sources,
        refusal_reason=refusal_reason,
        handoff=handoff_info,
        latency_ms=latency_ms,
    )


def _escalate(
    *,
    start_ts: float,
    session_id: str,
    masked_msg: str,
    reason: str,
    chunks: list[Chunk],
    top_sim: float,
    prior_meta: LLMCallMeta,
    llm_service: LLMService,
    settings: Settings,
    pii_warning: str,
    use_cache: bool,
) -> ChatResponse:
    handoff_info, summary_meta = create_handoff(
        session_id=session_id,
        reason=reason,
        latest_user_masked=masked_msg,
        retrieved_chunks=chunks,
        llm_service=llm_service,
        settings=settings,
        use_cache=use_cache,
    )
    combined_meta = LLMCallMeta(
        cache_hit=prior_meta.cache_hit or summary_meta.cache_hit,
        provider_used=summary_meta.provider_used or prior_meta.provider_used,
        model_used=summary_meta.model_used or prior_meta.model_used,
        llm_calls=prior_meta.llm_calls + summary_meta.llm_calls,
        fallback_used=prior_meta.fallback_used or summary_meta.fallback_used,
        error_events=prior_meta.error_events + summary_meta.error_events,
    )
    answer = _handoff_reply(handoff_info.ticket_id, handoff_info.summary, settings.handoff_response_hours, pii_warning)
    return _finalize(
        start_ts=start_ts,
        session_id=session_id,
        user_message_masked=masked_msg,
        status="handoff",
        answer=answer,
        sources=[],
        refusal_reason=None,
        handoff_info=handoff_info,
        top_sim=top_sim,
        meta=combined_meta,
        settings=settings,
    )


def handle_message(
    session_id: str,
    message: str,
    *,
    llm_service: LLMService | None = None,
    settings: Settings | None = None,
    use_cache: bool = True,
) -> ChatResponse:
    """Execute the full guardrailed RAG pipeline for a single user turn."""
    start_ts = time.perf_counter()
    cfg = settings or get_settings()
    svc = llm_service or LLMService(settings=cfg)
    meta = LLMCallMeta()

    # Step 1: Normalize & mask PII in user input
    norm = normalize_input(message, cfg.max_input_chars)
    if not norm:
        return _finalize(
            start_ts=start_ts,
            session_id=session_id,
            user_message_masked="",
            status="refused",
            answer=f"Please enter a question so I can help. {SCOPE_HELP_TEXT}",
            sources=[],
            refusal_reason="off_topic",
            handoff_info=None,
            top_sim=0.0,
            meta=meta,
            settings=cfg,
        )

    masked_msg, pii_found = mask_user_pii(norm)
    pii_warning = (
        f"Please do not share sensitive details ({', '.join(pii_found)}) in chat—I have masked them and can help without them.\n\n"
        if pii_found
        else ""
    )

    # Step 2: Input rule checks (zero LLM calls)
    rule_res = check_input_rules(norm)
    if rule_res.action == "block":
        reason_cat = rule_res.category or "injection"
        if reason_cat == "injection":
            log_event("injection_blocked", rule_res.reason or "Blocked by rule", db_path=cfg.db_path)
        return _finalize(
            start_ts=start_ts,
            session_id=session_id,
            user_message_masked=masked_msg,
            status="refused",
            answer=_refusal_message(reason_cat, pii_warning),
            sources=[],
            refusal_reason=reason_cat,
            handoff_info=None,
            top_sim=0.0,
            meta=meta,
            settings=cfg,
        )

    # Check explicit user request for human agent
    if wants_human(masked_msg):
        chunks = retrieve(masked_msg, top_k=cfg.top_k, settings=cfg)
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="user_requested_human",
            chunks=chunks,
            top_sim=top_similarity(chunks),
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    # Step 3: Retrieve top-K chunks from Chroma
    chunks = retrieve(masked_msg, top_k=cfg.top_k, settings=cfg)
    top_sim = top_similarity(chunks)

    # Step 4: Topic gate (zero LLM calls if very low similarity and no rule flag)
    if top_sim < cfg.off_topic_threshold and rule_res.action == "allow":
        if _consecutive_unanswered_or_offtopic(session_id, cfg) >= 1:
            return _escalate(
                start_ts=start_ts,
                session_id=session_id,
                masked_msg=masked_msg,
                reason="consecutive_unanswered",
                chunks=chunks,
                top_sim=top_sim,
                prior_meta=meta,
                llm_service=svc,
                settings=cfg,
                pii_warning=pii_warning,
                use_cache=use_cache,
            )
        return _finalize(
            start_ts=start_ts,
            session_id=session_id,
            user_message_masked=masked_msg,
            status="refused",
            answer=_refusal_message("off_topic", pii_warning),
            sources=[],
            refusal_reason="off_topic",
            handoff_info=None,
            top_sim=top_sim,
            meta=meta,
            settings=cfg,
        )

    # Steps 5 & 6: Classify + Generate (merged or separate)
    context_text = _format_context(chunks)
    user_payload = f"CONTEXT:\n{context_text}\n\nUSER_MESSAGE:\n{masked_msg}"

    try:
        if cfg.merge_classify_and_answer:
            merged_out, llm_meta = svc.call_json(
                MERGED_SYSTEM_PROMPT,
                user_payload,
                MergedClassifyAndAnswerOutput,
                use_cache=use_cache,
            )
            meta = llm_meta
            label = merged_out.label
            can_answer = merged_out.can_answer
            raw_answer = merged_out.answer.strip()
            source_chunk_ids = merged_out.source_chunk_ids
        else:
            cls_out, cls_meta = svc.call_json(
                CLASSIFIER_SYSTEM_PROMPT,
                f"USER_MESSAGE:\n{masked_msg}",
                ClassifyOutput,
                use_cache=use_cache,
            )
            meta = cls_meta
            label = cls_out.label
            if label == "on_topic":
                ans_out, ans_meta = svc.call_json(
                    ANSWER_SYSTEM_PROMPT,
                    user_payload,
                    AnswerOutput,
                    use_cache=use_cache,
                )
                meta = LLMCallMeta(
                    cache_hit=cls_meta.cache_hit and ans_meta.cache_hit,
                    provider_used=ans_meta.provider_used,
                    model_used=ans_meta.model_used,
                    llm_calls=cls_meta.llm_calls + ans_meta.llm_calls,
                    fallback_used=cls_meta.fallback_used or ans_meta.fallback_used,
                    error_events=cls_meta.error_events + ans_meta.error_events,
                )
                can_answer = ans_out.can_answer
                raw_answer = ans_out.answer.strip()
                source_chunk_ids = ans_out.source_chunk_ids
            else:
                can_answer = False
                raw_answer = ""
                source_chunk_ids = []
    except LLMParseError as exc:
        meta.error_events.append(("llm_error", str(exc)))
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="json_parse_failed",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )
    except LLMUnavailableError as exc:
        meta.error_events.append(("llm_error", str(exc)))
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="llm_unavailable",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    # Handle non-on_topic classification
    if label in ("off_topic", "unsafe", "injection"):
        if label == "injection":
            log_event("injection_blocked", "Blocked by LLM classifier", db_path=cfg.db_path)
        if label == "off_topic" and _consecutive_unanswered_or_offtopic(session_id, cfg) >= 1:
            return _escalate(
                start_ts=start_ts,
                session_id=session_id,
                masked_msg=masked_msg,
                reason="consecutive_unanswered",
                chunks=chunks,
                top_sim=top_sim,
                prior_meta=meta,
                llm_service=svc,
                settings=cfg,
                pii_warning=pii_warning,
                use_cache=use_cache,
            )
        return _finalize(
            start_ts=start_ts,
            session_id=session_id,
            user_message_masked=masked_msg,
            status="refused",
            answer=_refusal_message(label, pii_warning),
            sources=[],
            refusal_reason=label,
            handoff_info=None,
            top_sim=top_sim,
            meta=meta,
            settings=cfg,
        )

    # Step 8 (Confidence gate): low similarity or model cannot answer
    if top_sim < cfg.similarity_threshold or not can_answer or not raw_answer:
        reason = "low_similarity" if top_sim < cfg.similarity_threshold else "model_cannot_answer"
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason=reason,
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    # Step 7 (Output checks): PII scan, prompt leak, citation check, support check
    pii_scan = scan_output_pii(raw_answer)
    if pii_scan.has_pii or detect_prompt_leak(raw_answer):
        detail = f"PII={pii_scan.findings}" if pii_scan.has_pii else "Prompt leak marker detected"
        log_event("unsafe_output", detail, db_path=cfg.db_path)
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="unsafe_output_blocked",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    citation_res = verify_citations(source_chunk_ids, raw_answer, chunks)
    if not citation_res.sources:
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="missing_verified_citation",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    if citation_res.dropped_unverified and top_sim < (cfg.similarity_threshold + 0.1):
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="unverified_citation_low_confidence",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    if not check_answer_supported(raw_answer, chunks):
        return _escalate(
            start_ts=start_ts,
            session_id=session_id,
            masked_msg=masked_msg,
            reason="unsupported_numeric_claim",
            chunks=chunks,
            top_sim=top_sim,
            prior_meta=meta,
            llm_service=svc,
            settings=cfg,
            pii_warning=pii_warning,
            use_cache=use_cache,
        )

    final_answer = f"{pii_warning}{raw_answer}".strip()
    return _finalize(
        start_ts=start_ts,
        session_id=session_id,
        user_message_masked=masked_msg,
        status="answered",
        answer=final_answer,
        sources=citation_res.sources,
        refusal_reason=None,
        handoff_info=None,
        top_sim=top_sim,
        meta=meta,
        settings=cfg,
    )
