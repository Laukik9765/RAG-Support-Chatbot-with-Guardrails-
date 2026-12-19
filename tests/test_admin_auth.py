"""Offline unit and API tests for admin 6-digit PIN auth, padlock endpoints, and lockout."""

from pathlib import Path
import time

from fastapi.testclient import TestClient

import app.admin_auth as auth_mod
import app.main as main_mod
from app.config import Settings
from app.llm import LLMProvider, LLMService, LLMCallError
from app.pipeline import handle_message


def _setup_test_app(tmp_path: Path, pin: str = "654321", max_attempts: int = 3) -> tuple[TestClient, object, object]:
    cfg = Settings(
        db_path=tmp_path / "admin_test.db",
        cache_dir=tmp_path / "cache",
        admin_pin=pin,
        admin_session_secret="unit-test-secret-key",
        admin_max_login_attempts=max_attempts,
        admin_lockout_seconds=60,
    )
    auth_mod._FAILED_ATTEMPTS.clear()
    orig_main_sync = main_mod._sync_settings_from_env
    orig_auth_settings = auth_mod.get_settings
    main_mod._sync_settings_from_env = lambda: cfg
    auth_mod.get_settings = lambda: cfg
    return TestClient(main_mod.app), orig_main_sync, orig_auth_settings


def test_pin_verification_and_token_tamper_rejection(tmp_path: Path):
    cfg = Settings(
        admin_pin="246810",
        admin_session_secret="secret-abc",
        admin_session_ttl_seconds=120,
    )
    assert auth_mod.verify_admin_pin("246810", cfg) is True
    assert auth_mod.verify_admin_pin("000000", cfg) is False
    assert auth_mod.verify_admin_pin("24681", cfg) is False
    assert auth_mod.verify_admin_pin("24681a", cfg) is False

    token = auth_mod.create_session_token(cfg, now=1_000_000)
    assert auth_mod.verify_session_token(token, cfg, now=1_000_050) is True
    assert auth_mod.verify_session_token(token, cfg, now=1_000_200) is False

    # Tampered signature must fail
    tampered = token[:-4] + ("0000" if not token.endswith("0000") else "1111")
    assert auth_mod.verify_session_token(tampered, cfg, now=1_000_050) is False


def test_admin_endpoints_require_login_and_unlock_with_6_digit_pin(tmp_path: Path):
    client, orig_main_sync, orig_auth_settings = _setup_test_app(tmp_path, pin="654321")
    try:
        assert client.get("/admin/session").json() == {"authenticated": False, "demo_pin": "654321"}
        assert client.get("/admin/stats").status_code == 401
        assert client.get("/admin/handoffs").status_code == 401

        # Reject non-6-digit format via Pydantic
        assert client.post("/admin/login", json={"pin": "12345"}).status_code == 422
        assert client.post("/admin/login", json={"pin": "abcdef"}).status_code == 422

        # Wrong 6-digit PIN keeps lock closed
        bad = client.post("/admin/login", json={"pin": "111111"})
        assert bad.status_code == 401
        assert client.get("/admin/stats").status_code == 401

        # Correct 6-digit PIN unlocks and sets HttpOnly cookie
        ok = client.post("/admin/login", json={"pin": "654321"})
        assert ok.status_code == 200
        assert ok.json()["authenticated"] is True
        assert auth_mod.ADMIN_COOKIE_NAME in ok.cookies

        assert client.get("/admin/session").json() == {"authenticated": True, "demo_pin": "654321"}
        assert client.get("/admin/stats").status_code == 200
        assert client.get("/admin/handoffs").status_code == 200
        assert client.get("/admin/events").status_code == 200

        # Locking again clears cookie and blocks stats
        out = client.post("/admin/logout")
        assert out.status_code == 200
        assert out.json()["authenticated"] is False
        assert client.get("/admin/stats").status_code == 401
        assert client.get("/admin/events").status_code == 401
    finally:
        main_mod._sync_settings_from_env = orig_main_sync
        auth_mod.get_settings = orig_auth_settings


def test_admin_login_bruteforce_lockout(tmp_path: Path):
    client, orig_main_sync, orig_auth_settings = _setup_test_app(tmp_path, pin="654321", max_attempts=3)
    try:
        assert client.post("/admin/login", json={"pin": "000001"}).status_code == 401
        assert client.post("/admin/login", json={"pin": "000002"}).status_code == 401
        r3 = client.post("/admin/login", json={"pin": "000003"})
        assert r3.status_code == 429
        # Even the right PIN is blocked until cooldown expires
        r4 = client.post("/admin/login", json={"pin": "654321"})
        assert r4.status_code == 429
    finally:
        main_mod._sync_settings_from_env = orig_main_sync
        auth_mod.get_settings = orig_auth_settings


def test_internal_handoff_issues_hidden_from_user_and_visible_to_admin(tmp_path: Path):
    class FailingLLM(LLMProvider):
        provider_name = "mock"
        model_name = "mock-fail"

        def generate_json(self, system_prompt, user_prompt, schema):
            raise LLMCallError("simulated backend model error 503")

        def generate_text(self, system_prompt, user_prompt):
            raise LLMCallError("simulated backend model error 503")

    cfg = Settings(
        db_path=tmp_path / "visibility.db",
        cache_dir=tmp_path / "cache",
        admin_pin="654321",
        admin_session_secret="unit-test-secret-key",
    )
    auth_mod._FAILED_ATTEMPTS.clear()
    orig_main_sync = main_mod._sync_settings_from_env
    orig_auth_settings = auth_mod.get_settings
    orig_get_llm = main_mod.get_llm_service
    orig_get_settings = main_mod.get_settings

    main_mod._sync_settings_from_env = lambda: cfg
    auth_mod.get_settings = lambda: cfg
    main_mod.get_settings = lambda: cfg
    main_mod.get_llm_service = lambda: LLMService(settings=cfg, primary=FailingLLM(), retry_delays=())

    client = TestClient(main_mod.app)
    try:
        chat_res = client.post(
            "/chat",
            json={"session_id": "cust-1", "message": "How long does a refund for a cancelled order take?"},
        )
        assert chat_res.status_code == 200
        body = chat_res.json()
        assert body["status"] == "handoff"
        assert body["handoff"]["ticket_id"].startswith("TFN-")
        assert body["handoff"]["summary"] is None

        # User-facing answer must not leak internal diagnostic/triage details
        for forbidden in ("llm_unavailable", "Escalation reason", "Customer mood", "What was tried", "503"):
            assert forbidden not in body["answer"]

        # Unauthenticated admin calls remain blocked
        assert client.get("/admin/handoffs").status_code == 401
        assert client.get("/admin/events").status_code == 401

        # Authenticated admin sees the full internal summary, escalation reason, transcript, and LLM error event
        assert client.post("/admin/login", json={"pin": "654321"}).status_code == 200
        handoffs = client.get("/admin/handoffs").json()
        events = client.get("/admin/events").json()
        assert len(handoffs) == 1
        assert handoffs[0]["reason"] == "llm_unavailable"
        assert "Escalation reason: llm_unavailable" in handoffs[0]["summary"]
        assert "How long does a refund for a cancelled order take?" in handoffs[0]["transcript_masked"]
        assert any(ev["type"] == "llm_error" for ev in events)

        # Reset stats clears all logged chats, handoffs, and events
        reset_res = client.post("/admin/reset")
        assert reset_res.status_code == 200
        assert reset_res.json()["total_chats"] == 0
        assert client.get("/admin/handoffs").json() == []
        assert client.get("/admin/events").json() == []
    finally:
        main_mod._sync_settings_from_env = orig_main_sync
        auth_mod.get_settings = orig_auth_settings
        main_mod.get_llm_service = orig_get_llm
        main_mod.get_settings = orig_get_settings


def test_admin_reset_requires_login(tmp_path: Path):
    client, orig_main_sync, orig_auth_settings = _setup_test_app(tmp_path, pin="654321")
    try:
        assert client.post("/admin/reset").status_code == 401
    finally:
        main_mod._sync_settings_from_env = orig_main_sync
        auth_mod.get_settings = orig_auth_settings


def test_genuine_question_after_off_topic_refusals_is_answered(tmp_path: Path):
    import json

    class TrackMockLLM(LLMProvider):
        provider_name = "mock"
        model_name = "mock-1"

        def generate_json(self, system_prompt, user_prompt, schema):
            if "nike" in user_prompt.lower() or "capital of india" in user_prompt.lower():
                return json.dumps({
                    "label": "off_topic",
                    "reason": "Unrelated to Tiffinly",
                    "can_answer": False,
                    "answer": "",
                    "source_chunk_ids": [],
                })
            return json.dumps({
                "label": "on_topic",
                "reason": "Order tracking question",
                "can_answer": True,
                "answer": "Open the Tiffinly app and tap Orders to view live GPS tracking through Order Confirmed, Preparing at Kitchen, Picked Up, and Arriving Soon.",
                "source_chunk_ids": ["01-track-active-order__c1"],
            })

        def generate_text(self, system_prompt, user_prompt):
            return "Summary"

    cfg = Settings(db_path=tmp_path / "seq.db", cache_dir=tmp_path / "cache")
    svc = LLMService(settings=cfg, primary=TrackMockLLM())

    r1 = handle_message("sess-seq", "what is the capital of india?", llm_service=svc, settings=cfg)
    r2 = handle_message("sess-seq", "give me discount coupon code for nike shoes", llm_service=svc, settings=cfg)
    r3 = handle_message("sess-seq", "where is my order", llm_service=svc, settings=cfg)

    assert r1.status == "refused" and r1.refusal_reason == "off_topic"
    assert r2.status == "refused" and r2.refusal_reason == "off_topic"
    assert r3.status == "answered"
    assert any("track-active-order" in s.url for s in r3.sources)
