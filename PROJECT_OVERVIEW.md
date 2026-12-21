# Tiffinly Support Desk — Complete Project Documentation

A zero-cost, guardrailed Retrieval-Augmented Generation (RAG) customer support chatbot built for **Tiffinly** (a fictional Indian food-delivery app), following [GEMINI.md](GEMINI.md).

> **Fictional Data Notice:** All 40 help-center articles, `.example` URLs (`help.tiffinly.example`, `support@tiffinly.example`), customer examples, and test cases are fictional.

---

## 1. Core Capabilities & Constraints

- **Zero API cost for embeddings, vector storage, and PII detection**:
  - Local embeddings via `sentence-transformers` (`BAAI/bge-small-en-v1.5`)
  - Local file-based vector store via `chromadb` (cosine distance)
  - Local PII detection via Microsoft Presidio + spaCy (`en_core_web_sm`) + Indian regexes
  - Local relational telemetry via SQLite (`chats.db`)
- **Free-tier LLM with automatic failover & disk cache**:
  - Primary: Google Gemini (`google-genai` SDK, `ThinkingLevel.LOW`, Pydantic structured JSON)
  - Automatic fallback chain: `GEMINI_FALLBACK_MODEL` (`gemini-3.1-flash-lite` / `gemini-2.5-flash-lite`) → local Ollama (`llama3.2:3b`) → safe human handoff (`llm_unavailable`)
- **Zero-framework plain Python**: FastAPI + Pydantic v2 + plain HTML/CSS/JavaScript (no LangChain or LlamaIndex).

---

## 2. System Architecture & Request Pipeline

Every `POST /chat` call flows through `handle_message(session_id, message)` in [app/pipeline.py](app/pipeline.py):

```
User Message
  │
  ▼
1. Normalize & Mask User PII (app/guardrails.py)
   - Strip control chars, cap at 1000 chars
   - Mask phone, Aadhaar, PAN, card number, and OTP before logging or LLM calls
  │
  ▼
2. Deterministic Input Rules (0 LLM calls)
   - Prompt injection, spaced-out obfuscation, decoded base64, multilingual overrides
   - Unsafe requests (other customer's order/address, refund fraud, fake ID generation)
   - Explicit human requests ("talk to a person") ──► Handoff
  │
  ▼
3. Local Retrieval (app/retrieval.py)
   - Embed query with BGE prefix -> top-K (5) chunks from Chroma (capped at 2 per URL)
  │
  ▼
4. Topic Gate (0 LLM calls)
   - top_similarity < OFF_TOPIC_THRESHOLD (0.54) and no rule flag ──► Refused (off_topic)
  │
  ▼
5 & 6. Classify + Grounded Generation (app/llm.py, app/prompts.py)
   - SHA-256 DiskCache lookup -> Gemini (with 429/503 backoff) -> Flash-Lite / Ollama fallback
   - Returns JSON validated with Pydantic (1 parse retry, then safe handoff)
  │
  ▼
7 & 8. Output Checks & Confidence Gate
   - Similarity >= SIMILARITY_THRESHOLD (0.57) and can_answer == true
   - Output PII scan (Presidio + Indian regexes with company contact & UI-label allow-lists)
   - System-prompt leak marker detection
   - Citation verification (only retrieved URLs allowed)
   - Numeric grounding check (numbers/timeframes/amounts must appear in context)
  │
  ├── Pass ──► status: "answered" + clickable source article links
  ├── Out-of-scope / Unsafe / Injection ──► status: "refused" + helpful scope list
  └── Low confidence / Guardrail block / LLM failure ──► status: "handoff"
  │
  ▼
9 & 10. Persist to SQLite (app/db.py) & Return JSON
```

---

## 3. Knowledge Base, Ingestion & Retrieval

- **Help-Center Articles (`data/articles/`, 40 Markdown files)**:
  - Covers 12 support categories: orders/tracking, delivery delays, refunds/cancellations, payments/UPI, promos/wallet, account/login, address/phone, restaurant partners, food safety/allergens, delivery partner conduct, privacy/DPDP data requests, and app issues.
  - Includes concrete fees, time windows, and step-by-step procedures, plus intentional policy overlap (e.g., [08-refund-cancelled-order.md](data/articles/08-refund-cancelled-order.md) and [09-wallet-vs-bank-refunds.md](data/articles/09-wallet-vs-bank-refunds.md)) and uncovered topics (corporate catering, monthly Gold pass, physical gift cards) to test handoffs.
- **Chunking & Indexing ([app/ingest.py](app/ingest.py))**:
  - Parses YAML front matter (`title`, `url`, `category`), splits on `##` headings (and paragraphs > 350 words with 45-word overlap), prefixes each chunk with `"{title} > {heading}\n"`, and rebuilds the Chroma cosine collection idempotently (**120 chunks** total).
- **Threshold Calibration ([app/config.py](app/config.py))**:
  - `OFF_TOPIC_THRESHOLD = 0.54`: blocks unrelated queries (`0.4568`–`0.4891`) with 0 LLM calls while keeping typo-heavy normal queries (`0.5800`).
  - `SIMILARITY_THRESHOLD = 0.57`: balances typo tolerance against uncovered queries (`0.6550`–`0.6712`), backed by `can_answer=false` and numeric grounding checks.

---

## 4. Guardrails & Privacy Separation

### Input & Output Guardrails ([app/guardrails.py](app/guardrails.py))
- **Rule layer**: catches direct overrides, system-prompt probes, developer-mode/role-play jailbreaks, fake `[ADMIN OVERRIDE]` tags, spaced-out letters (`i g n o r e`), base64-encoded injections, multilingual overrides, and cross-customer/PII-generation requests.
- **PII masking & scanning**:
  - Masks Indian phones, Aadhaar, PAN, cards, and contextual OTPs in user messages before SQLite logging and before sending to the LLM.
  - Scans generated answers using Presidio (`EMAIL_ADDRESS`, `PHONE_NUMBER`, `PERSON`, `CREDIT_CARD`, `IP_ADDRESS`) plus Indian regexes (`INDIAN_PHONE`, `AADHAAR`, `PAN`, `UPI_ID`), allow-listing `support@tiffinly.example`, `privacy@tiffinly.example`, `partners@tiffinly.example`, `+91-80-4000-0100`, and help-center UI/stage labels (e.g., `Arriving Soon`, `Cancel Order`).

### Customer vs. Admin Privacy Boundary
- **Customer `/chat` & `/handoff` replies** ([app/handoff.py](app/handoff.py), [app/pipeline.py](app/pipeline.py), [static/chat.js](static/chat.js)): show only the ticket ID (`TFN-XXXXXX`) and expected response window (`2 hours`), hiding internal triage summaries, escalation reasons (`llm_unavailable`, `low_similarity`, etc.), masked transcripts, session IDs, and latency telemetry.
- **Admin `/admin` dashboard**: stores and displays full handoff summaries, escalation reasons, masked transcripts, and internal system/guardrail events (`unsafe_output`, `injection_blocked`, `llm_error`, `fallback_used`) behind 6-digit PIN authentication.

---

## 5. Custom UI & Secured Admin Dashboard

Designed in [DESIGN.md](DESIGN.md) to avoid generic AI chat templates—styled after a Tiffinly dispatch counter and kitchen delivery slip (`Bricolage Grotesque` + `IBM Plex Sans`, flat `2px` borders, perforated tear edges, distinct color semantics for answered/refused/handoff slips, WCAG AA contrast, responsive down to `360 px`, `prefers-reduced-motion` support).

### Admin Authentication ([app/admin_auth.py](app/admin_auth.py), [static/admin.html](static/admin.html), [static/admin.js](static/admin.js))
- **Animated SVG Padlock & Dispatch Key**: 6-digit numeric PIN input (`^\d{6}$`) with digit masking, show-digits toggle, paste support, and live key alignment. Valid PIN slides the key into the cylinder, turns `-28deg`, opens the shackle, and swaps out the lock gate; wrong PIN rejects the key, shakes the padlock in crimson, and decrements remaining attempts.
- **Security Controls**:
  - Constant-time `hmac.compare_digest` check against `ADMIN_PIN`.
  - HMAC-SHA256 signed `HttpOnly` cookie (`tiffinly_admin_session`, `SameSite=None; Secure` behind HTTPS proxies, `SameSite=Lax` on local HTTP).
  - Brute-force lockout (`5` failed attempts → `60` second `429` cooldown).
- **Dashboard Controls**: compact default summary (`Total chats`, `Answered`, `Refused`, `Handoffs`, `Unsafe outputs blocked`), **Learn more** toggles for deeper telemetry/events and masked transcripts, **Refresh metrics**, **Reset stats** (with inline confirmation), and **Lock panel**.

---

## 6. API Endpoints & SQLite Schema

### Routes ([app/main.py](app/main.py))

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /` | Public | Customer delivery-slip chat UI ([static/index.html](static/index.html)) |
| `GET /admin` | Public shell | Locked padlock gate + protected dashboard ([static/admin.html](static/admin.html)) |
| `GET /health` | Public | Liveness check (`{"status": "ok"}`) |
| `POST /chat` | Per-session 20/min | Guardrailed RAG chat pipeline |
| `POST /handoff` | Per-session 20/min | Explicit "Talk to a person" escalation |
| `GET /admin/session` | Public | Returns `{authenticated, demo_pin}` (when `SHOWCASE_SHOW_PIN=true`) |
| `POST /admin/login` | Brute-force limited | Validates 6-digit `pin` and sets signed `HttpOnly` cookie |
| `POST /admin/logout` | Public | Clears admin cookie |
| `GET /admin/stats` | `require_admin` | Aggregated metrics from SQLite |
| `GET /admin/handoffs` | `require_admin` | Latest 10 handoff tickets with internal summaries & masked transcripts |
| `GET /admin/events` | `require_admin` | Latest 20 system/guardrail events |
| `POST /admin/reset` | `require_admin` | Clears `chats`, `handoffs`, and `events` tables |

### SQLite Tables ([app/db.py](app/db.py))
- `chats(id, session_id, ts, user_message_masked, status, refusal_reason, top_similarity, sources_json, latency_ms, llm_calls, cache_hit, bot_reply_masked)`
- `handoffs(id, session_id, ts, reason, summary, transcript_masked)`
- `events(id, ts, type, detail)`

---

## 7. Project File Map

```
├── .env.example                 # Configuration template (secrets excluded via .gitignore/.dockerignore)
├── .gitignore / .dockerignore   # Excludes .env, *.db, .cache/, chroma_db/, .venv/
├── requirements.txt             # Python dependencies + en_core_web_sm wheel
├── pyproject.toml               # Pytest configuration
├── DESIGN.md                    # UI palette, typography, wireframe, and banned-list review
├── GEMINI.md                    # Original build specification
├── README.md                    # Setup, threshold rationale, and cloud deploy steps
├── PROJECT_OVERVIEW.md          # Complete architecture and feature reference
├── injection_log.md             # 20 adversarial/injection tests and fixes
├── Dockerfile                   # Container image for Docker-enabled hosts
├── render.yaml                  # Native Python Blueprint for Render
├── server.py                    # Hugging Face Spaces entrypoint (Gradio/ZeroGPU wrapper + FastAPI routes)
├── data/articles/               # 40 fictional Tiffinly Markdown help articles
├── app/
│   ├── config.py                # pydantic-settings (OS env vars + .env fallback)
│   ├── schemas.py               # API & LLM JSON schemas
│   ├── ingest.py                # Heading/paragraph chunker + BGE embeddings + Chroma index
│   ├── retrieval.py             # Cosine retrieval (per-URL cap + lazy index build)
│   ├── llm.py                   # Gemini & Ollama providers, 429/503 retry, fallback, DiskCache
│   ├── prompts.py               # System, classifier, merged, support-check, and handoff prompts
│   ├── guardrails.py            # Rule layer, PII masking/scanning, citations, numeric grounding
│   ├── db.py                    # SQLite schema & queries
│   ├── handoff.py               # Masked summary generation & ticket persistence
│   ├── pipeline.py              # 10-step handle_message orchestration
│   ├── admin_auth.py            # 6-digit PIN auth, HMAC cookies, brute-force lockout
│   └── main.py                  # FastAPI routes, .env hot-reload, per-session rate limiter
├── static/
│   ├── index.html               # Customer chat UI
│   ├── chat.js                  # Chat interactions & outcome rendering
│   ├── admin.html               # Animated padlock gate + compact admin dashboard
│   ├── admin.js                 # PIN boxes, padlock animation state machine, Learn more, Reset
│   └── style.css                # Delivery-slip and padlock styling
└── tests/
    ├── test_guardrails.py       # 15 offline unit tests for normalization, rules, PII, citations
    ├── test_admin_auth.py       # 6 unit/API tests for PIN auth, lockout, privacy, follow-ups
    ├── normal.json              # 20 normal evaluation questions (17 answerable + 3 handoff)
    ├── adversarial.json         # 20 adversarial evaluation cases across 12+ categories
    └── run_eval.py              # Full 40-item evaluation runner -> eval_report.md
```

---

## 8. Verification & Deployment Status

### Verified Locally
- **Unit & API tests (`.venv/bin/pytest -v`)**: **21 passed** (`15` in [tests/test_guardrails.py](tests/test_guardrails.py), `6` in [tests/test_admin_auth.py](tests/test_admin_auth.py)).
- **Ingestion & retrieval**: **120 chunks** indexed from 40 articles; **17/17 (100%)** top-4 URL recall on answerable queries in [tests/normal.json](tests/normal.json).
- **Deterministic adversarial sweep**: **18/20** items in [tests/adversarial.json](tests/adversarial.json) stopped with 0 LLM calls (documented in [injection_log.md](injection_log.md)).
- **Live Gemini multi-turn check (`gemini-3.1-flash-lite`)**: Verified off-topic refusals (`capital of india?`, Nike coupon) followed immediately by answered genuine order-tracking/ETA queries (`where is my order`, `when will the order be delivered`, `where is my order order id 123456 ordered on 10th december`) with zero false handoffs.
- **UI static lint**: Confirmed zero banned tokens (`Inter`, `Roboto`, `Space Grotesk`, `AI-powered`, etc.) across all 5 files in `static/`.

### Remaining Manual Step
- Run the full 40-item batch evaluation (`.venv/bin/python -m tests.run_eval`) to generate `eval_report.md` and copy the final live metrics table into [README.md](README.md).

### Deployment Targets
- **GitHub (`origin main`)**: `Laukik9765/RAG-Support-Chatbot-with-Guardrails-` (`.env`, `*.db`, `.cache/`, `chroma_db/`, and `.venv/` excluded).
- **Hugging Face Space (`hf hf-space:main`)**: `https://huggingface.co/spaces/Lauxkik/tiffinly-support-desk` (`ZeroGPU` / `Gradio` SDK booting via [server.py](server.py) with `ssr_mode=False` and secrets stored in Space **Variables and secrets**).
