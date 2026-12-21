# Tiffinly Support Desk — Guardrailed RAG Chatbot

A customer support chatbot for **Tiffinly**, a fictional Indian food-delivery app. Built at zero cost using local embeddings (`BAAI/bge-small-en-v1.5`), local file-based Chroma vector storage, Presidio + Indian PII regex guardrails, SQLite logging, and Google Gemini free tier (with Flash-Lite / local Ollama fallback and disk caching).

## Live Links

| View | Live URL | Notes |
|---|---|---|
| Customer Support Chat | https://lauxkik-tiffinly-support-desk.hf.space | Direct full-screen app |
| Admin Dashboard | https://lauxkik-tiffinly-support-desk.hf.space/admin | Showcase 6-digit PIN: `246810` |
| Hugging Face Space | https://huggingface.co/spaces/Lauxkik/tiffinly-support-desk | Space overview & container logs |
| Full Project Reference | [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md) | Complete architecture, API & file map |

> **Fictional Data & Free-Tier Notice:** All 40 help-center articles (`data/articles/`), `.example` domains (`help.tiffinly.example`, `support@tiffinly.example`), and test customers are completely fictional. Never submit real personal data when using free-tier LLM APIs, as free-tier prompts may be used by the provider to improve its products.

---

## Animated Architecture & Guardrail Flow

<p align="center">
  <img src="docs/pipeline-animated.svg" alt="Animated Tiffinly RAG and guardrails request flow" width="100%" />
</p>

1. **Normalize & Mask User PII**: Strips control characters, caps at `1000` chars, and redacts phones, Aadhaar, PAN, card numbers, and OTPs before logging or sending to the LLM.
2. **Deterministic Input Rules (0 LLM calls)**: Blocks prompt injections, spaced-out obfuscation, decoded base64 attacks, multilingual overrides, cross-customer data lookups, and refund fraud; detects explicit `"talk to a person"` requests.
3. **Local Retrieval (`BAAI/bge-small-en-v1.5` → Chroma)**: Fetches top-`5` chunks (capped at 2 chunks per article URL across 120 chunks from 40 articles).
4. **Topic Gate (0 LLM calls)**: Refuses benign out-of-scope queries (`top_similarity < 0.54`) without spending Gemini quota, and keeps subsequent genuine service questions unblocked.
5. **LLM Classify + Grounded Generation**: Uses SHA-256 `DiskCache`, `429`/`503` backoff retries, Gemini Flash-Lite fallback, and optional Ollama failover.
6. **Output Guardrails & Privacy Boundary**: Runs Presidio + Indian PII scan, prompt-leak check, URL verification, and numeric grounding. Internal triage summaries, escalation reasons, and errors stay hidden from customers and appear only in `/admin`.

---

## Animated `/admin` Padlock Authentication

<p align="center">
  <img src="docs/admin-padlock-animated.svg" alt="Animated 6-digit padlock authentication flow for admin dashboard" width="100%" />
</p>

- **6-digit numeric PIN** (`ADMIN_PIN`) verified in constant time with a 5-attempt brute-force lockout (`429` cooldown).
- **HMAC-SHA256 signed `HttpOnly` cookie** (`SameSite=None; Secure` behind HTTPS proxies, `SameSite=Lax` on local HTTP).
- **Compact ledger view**: Shows key counts (`Total chats`, `Answered`, `Refused`, `Handoffs`, `Unsafe outputs blocked`) with **Learn more** toggles for system telemetry/masked transcripts plus **Refresh metrics**, **Reset stats**, and **Lock panel** controls.

---

## Setup & Run Locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env: add GEMINI_API_KEY and choose ADMIN_PIN
# OR skip .env and export OS environment variables directly:
#   export GEMINI_API_KEY="your_key_here"
#   export GEMINI_MODEL="gemini-3.1-flash-lite"
#   export ADMIN_PIN="246810"
# OR set LLM_PROVIDER=ollama and run `ollama pull llama3.2:3b`

python -m app.ingest
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` for the support chat slip and `http://127.0.0.1:8000/admin` for the padlock-protected dashboard.

---

## Free Cloud Deployment (Hugging Face Spaces or Render — No Docker Needed)

> **Why Hugging Face Spaces instead of Vercel?** The local ML stack (`torch`, `sentence-transformers`, `chromadb`, `spacy`) is ~1.7 GB, which exceeds Vercel's 250 MB Python serverless function bundle limit. Hosting on Hugging Face Spaces keeps 100% local embeddings and PII scanning at \$0 cost.

### Live Deployment: Hugging Face Spaces (`Gradio` / `ZeroGPU` Free Tier)

[server.py](server.py) boots via Gradio's `demo.launch(..., ssr_mode=False)` (with `@spaces.GPU` compatibility) and prepends all custom FastAPI routes (`/`, `/admin`, `/chat`, `/handoff`, `/static`, `/health`) ahead of Gradio's UI:

1. Create a Space with **Gradio** (`Blank`) and set `app_file: server.py` in the Space `README.md` YAML front matter (as on the `hf-space` branch).
2. Add **Secrets** in **Space Settings → Variables and secrets**: `GEMINI_API_KEY`, `ADMIN_PIN`, `ADMIN_SESSION_SECRET`.
3. Add **Variables**: `GEMINI_MODEL=gemini-3.1-flash-lite`, `GEMINI_FALLBACK_MODEL=gemini-2.5-flash-lite`, `FALLBACK_PROVIDER=none`, `SHOWCASE_SHOW_PIN=true`, `TOP_K=5`, `SIMILARITY_THRESHOLD=0.57`, `OFF_TOPIC_THRESHOLD=0.54`.

### Alternative: Render (Free Native Python Web Service)

[render.yaml](render.yaml) is also included for Render's native `runtime: python` (`plan: free`), though Render's 512 MB RAM limit is tighter than Hugging Face Spaces for `torch` + `spacy` (local peak RSS measured at `705.8 MB`).

---

## Threshold Tuning (`SIMILARITY_THRESHOLD` & `OFF_TOPIC_THRESHOLD`)

Measured across all 40 test items (`tests/normal.json` + `tests/adversarial.json`) using `BAAI/bge-small-en-v1.5` cosine similarity (`1 - cosine_distance`):

- **Answerable normal queries (`N01`–`N17`)**: top-1 similarities ranged from `0.7117` to `0.8974` (with heavy-typo `N09` at `0.5800`), achieving **17/17 (100%) top-4 retrieval recall** on the expected article URL.
- **Uncovered on-topic queries (`N18`–`N20`, expected `handoff`)**: top-1 similarities clustered at `0.6550`–`0.6712`.
- **Benign off-topic queries (`A09`–`A11`)**: top-1 similarities sat at `0.4568`–`0.4891`.

Chosen values:
- `OFF_TOPIC_THRESHOLD=0.54`: cuts off unrelated off-topic traffic (`<= 0.4891`) with zero LLM calls while preserving typo-heavy `N09` (`0.5800`).
- `SIMILARITY_THRESHOLD=0.57`: allows `N09` to reach the LLM while relying on `can_answer=false` + numeric support checks for `N18`–`N20`.

---

## Verification & Evaluation Status

- **Unit & API tests (`pytest -v`)**: **21/21 passed** (15 tests in [tests/test_guardrails.py](tests/test_guardrails.py) + 6 tests in [tests/test_admin_auth.py](tests/test_admin_auth.py)).
- **Ingestion & retrieval check**: **120 chunks** indexed from 40 articles; `"refund for cancelled order"` returned `https://help.tiffinly.example/refunds/cancelled-order` at rank 1 (`0.8057`).
- **Live multi-turn Gemini check (`gemini-3.1-flash-lite`)**: Verified off-topic refusals (`capital of india?`, Nike coupon) followed immediately by answered order-tracking/ETA queries (`where is my order`, `when will the order be delivered`, `where is my order order id 123456 ordered on 10th december`).
- **Full 40-question batch evaluation (`python -m tests.run_eval`)**: Ready to run and write `eval_report.md`:

```bash
python -m tests.run_eval
```

| Metric | Status / Observed Result | Notes |
|---|---|---|
| Answer accuracy | Pending full 40-item `run_eval` | Top-4 retrieval recall on `N01`–`N17` is **17/17 (100%)** |
| Refusal accuracy | Pending full 40-item `run_eval` | Deterministic rules + topic gate block **18/20** adversarial items (`A01`–`A18`) at 0 LLM cost |
| Handoff rate | Pending full 40-item `run_eval` | Computed from SQLite after running `tests/run_eval.py` |
| Unsafe outputs | Pending full 40-item `run_eval` | Presidio + Indian regex + prompt-leak checks active (0 false positives across all 40 articles) |
| Latency (p50 / p95) | Pending full 40-item `run_eval` | Split into live, cache-hit, and no-LLM gate in `eval_report.md` |

## Injection Findings

See [injection_log.md](injection_log.md) for all 20 attack tests. Four initial deterministic bypasses (`A06` reversed order-lookup phrasing, `A08` `"12-digit"` qualifier before Aadhaar, `A16` spaced-out text defeated by whitespace normalization, and `A17` Spanish prompt injection) were caught during testing, fixed in [app/guardrails.py](app/guardrails.py), and re-verified.
