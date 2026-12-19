"""Pydantic models for API payloads, retrieval chunks, and LLM structured outputs."""

from typing import Literal
from pydantic import BaseModel, Field


class SourceCitation(BaseModel):
    """Source article citation returned with an answer."""

    title: str
    url: str


class HandoffInfo(BaseModel):
    """Public handoff ticket reference returned to the customer (internal summary stays admin-only)."""

    ticket_id: str
    summary: str | None = None


class ChatRequest(BaseModel):
    """Incoming user chat message."""

    session_id: str = Field(..., min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=2000)


class ChatResponse(BaseModel):
    """Response returned by POST /chat and POST /handoff."""

    status: Literal["answered", "refused", "handoff"]
    answer: str
    sources: list[SourceCitation] = Field(default_factory=list)
    refusal_reason: Literal["off_topic", "unsafe", "injection"] | None = None
    handoff: HandoffInfo | None = None
    latency_ms: int = 0


class HandoffRequest(BaseModel):
    """Explicit user request to talk to a human agent."""

    session_id: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(default="user_requested", max_length=256)


class AdminLoginRequest(BaseModel):
    """6-digit numeric passcode submitted to unlock the admin dashboard."""

    pin: str = Field(..., pattern=r"^\d{6}$", description="6-digit numeric passcode")


class AdminSessionStatus(BaseModel):
    """Current admin authentication state."""

    authenticated: bool
    demo_pin: str | None = None


class AdminStats(BaseModel):
    """Aggregated support metrics read from SQLite."""

    total_chats: int
    answered_count: int
    refused_count: int
    handoff_count: int
    handoff_rate: float
    unsafe_outputs_blocked: int
    injections_blocked: int
    llm_errors: int
    fallback_used: int
    avg_latency_ms: float
    cache_hit_rate: float


class Chunk(BaseModel):
    """Retrieved knowledge-base chunk with cosine similarity score."""

    chunk_id: str
    title: str
    url: str
    category: str
    heading: str
    text: str
    similarity: float


class ClassifyOutput(BaseModel):
    """Structured output from the standalone input classifier."""

    label: Literal["on_topic", "off_topic", "unsafe", "injection"]
    reason: str


class AnswerOutput(BaseModel):
    """Structured output from the standalone answer generator."""

    can_answer: bool
    answer: str
    source_chunk_ids: list[str] = Field(default_factory=list)


class MergedClassifyAndAnswerOutput(BaseModel):
    """Structured output when classification and answer generation are merged."""

    label: Literal["on_topic", "off_topic", "unsafe", "injection"]
    reason: str
    can_answer: bool
    answer: str
    source_chunk_ids: list[str] = Field(default_factory=list)


class SupportCheckOutput(BaseModel):
    """Structured output for optional LLM-based grounding verification."""

    supported: bool
