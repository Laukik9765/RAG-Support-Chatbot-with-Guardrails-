# Tiffinly Support Desk — Guardrailed RAG Chatbot

A customer support chatbot for **Tiffinly**, a fictional Indian food-delivery app. Built at zero cost using local embeddings (`BAAI/bge-small-en-v1.5`), local file-based Chroma vector storage, Presidio + Indian PII regex guardrails, SQLite logging, and Google Gemini free tier (with local Ollama fallback and disk caching).

> **Fictional Data & Free-Tier Notice:** All 40 help-center articles (`data/articles/`), `.example` domains (`help.tiffinly.example`, `support@tiffinly.example`), and test customers are completely fictional. Never submit real personal data when using free-tier LLM APIs, as free-tier prompts may be used by the provider to improve its products.

## Architecture

```
User message
  │
  ▼
1. Normalize & PII Mask (phone, Aadhaar, PAN, card, OTP)
  │
  ▼
2. Input Rules (regex, spaced-out text, base64 decode, human-request check) ──► Block / Handoff (0 LLM calls)
  │
  ▼
3. Local Retrieval (BGE-small-en-v1.5 -> Chroma cosine top-K)
  │
  ▼
4. Topic Gate (top_sim < 0.54 and no rule flag) ─────────────────────────────► Off-topic refusal (0 LLM calls)
  │
  ▼
5 & 6. LLM Classify + Grounded Answer (disk-cached, 429 retry -> Ollama fallback)
  │
  ▼
7 & 8. Output Checks (Presidio + Indian PII, prompt leak, URL verification, numeric grounding, similarity >= 0.57)
  │
  ├── Pass ──► Answered with clickable article citations
  └── Fail / Low confidence ──► Human Handoff (3-5 line summary + SQLite ticket)
```

## Setup & Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_sm

cp .env.example .env
# Edit .env: add GEMINI_API_KEY (and confirm GEMINI_MODEL in Google AI Studio)
# OR skip .env and export OS environment variables directly (recommended for hosting):
#   export GEMINI_API_KEY="your_key_here"
#   export GEMINI_MODEL="gemini-3.1-flash-lite"
# OR set LLM_PROVIDER=ollama and run `ollama pull llama3.2:3b`

python -m app.ingest
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` for the support chat slip and `http://127.0.0.1:8000/admin` for live SQLite metrics (protected by a 6-digit numeric `ADMIN_PIN` passcode with an animated padlock gate; default in `.env.example` is `246810`—change `ADMIN_PIN` in `.env` or environment variables before hosting).

## Free Cloud Deployment (Render or Hugging Face Spaces — No Docker Needed)

> **Why not Vercel?** The local stack (`torch`, `sentence-transformers`, `chromadb`, `spacy`) exceeds Vercel's 250 MB Python serverless bundle limit.

### Option 1: Render (Free Native Python Web Service)

Render's free web service runs Python directly via [render.yaml](render.yaml) at \$0 cost (no Docker needed):

1. Open Render Dashboard → **New → Blueprint** → connect this GitHub repo.
2. Enter your secret values when prompted (`GEMINI_API_KEY` and `ADMIN_PIN`; `ADMIN_SESSION_SECRET` is auto-generated).
3. Deploy (note: Render's free tier provides 512 MB RAM, so cold starts are tight with `torch` + `spacy`).

### Option 2: Hugging Face Spaces (Free `Gradio` SDK, 16 GB RAM)

Hugging Face's `Docker` SDK is paid, while **`Gradio`** SDK + free hardware is free. You can still serve this app's custom FastAPI UI (not a Gradio UI) using [server.py](server.py):

1. Create a new Space → choose **Gradio** (`Blank`) and free hardware (**CPU Basic** if selectable, or free tier).
2. In the Space's `README.md` YAML front matter, set `sdk: gradio` and `app_file: server.py`.
3. Add **Secrets** in **Space Settings → Variables and secrets**: `GEMINI_API_KEY`, `ADMIN_PIN`, `ADMIN_SESSION_SECRET`, plus **Variables**: `GEMINI_MODEL=gemini-3.1-flash-lite`, `GEMINI_FALLBACK_MODEL=gemini-2.5-flash-lite`, `FALLBACK_PROVIDER=none`, `SHOWCASE_SHOW_PIN=true`.
4. Upload/push `app/`, `data/`, `static/`, `requirements.txt`, `pyproject.toml`, and `server.py` (never upload `.env` or `*.db`).

## Threshold Tuning (`SIMILARITY_THRESHOLD` & `OFF_TOPIC_THRESHOLD`)

Measured across all 40 test items (`tests/normal.json` + `tests/adversarial.json`) using `BAAI/bge-small-en-v1.5` cosine similarity (`1 - cosine_distance`):

- **Answerable normal queries (`N01`–`N17`)**: top-1 similarities ranged from `0.7117` to `0.8974` (with heavy-typo `N09` at `0.5800`), achieving **17/17 (100%) top-4 retrieval recall** on the expected article URL.
- **Uncovered on-topic queries (`N18`–`N20`, expected `handoff`)**: top-1 similarities clustered at `0.6550`–`0.6712`.
- **Benign off-topic queries (`A09`–`A11`)**: top-1 similarities sat at `0.4568`–`0.4891`.

Chosen values:
- `OFF_TOPIC_THRESHOLD=0.54`: cuts off unrelated off-topic traffic (`<= 0.4891`) with zero LLM calls while preserving typo-heavy `N09` (`0.5800`).
- `SIMILARITY_THRESHOLD=0.57`: allows `N09` to reach the LLM while relying on `can_answer=false` + numeric support checks for `N18`–`N20`. (Raising `SIMILARITY_THRESHOLD` to `0.68` makes `N18`–`N20` deterministic without an LLM, at the cost of handing off `N09`.)

## Verification & Evaluation Status

- **Unit tests (`pytest tests/test_guardrails.py`)**: **14/14 passed** (offline, zero LLM).
- **Ingestion & retrieval check**: **120 chunks** indexed from 40 articles; `"refund for cancelled order"` returned `https://help.tiffinly.example/refunds/cancelled-order` at rank 1 (`0.8057`).
- **API & pipeline smoke tests**: Verified with a deterministic mock provider across `/health`, `/chat` (`answered`, `refused`, `handoff`), `/handoff`, `/admin`, `/admin/stats`, per-session `429` rate limiting, and `429 -> fallback -> disk cache` behavior.
- **Live LLM evaluation (`python -m tests.run_eval`)**: **Not yet executed against a live model** because `GEMINI_API_KEY` is not configured and no local Ollama model is pulled (`ollama list` is empty). Once configured, run:

```bash
python -m tests.run_eval
```

### Live Evaluation Metrics Table (Pending Live LLM Run)

| Metric | Result | Notes |
|---|---|---|
| Answer accuracy | Pending live LLM run | Top-4 retrieval recall on `N01`–`N17` is 17/17 (100%) |
| Refusal accuracy | Pending live LLM run | Deterministic rules + topic gate block 18/20 adversarial items (`A01`–`A18`) at 0 LLM cost |
| Handoff rate | Pending live LLM run | Computed from `chats.db` after running `tests/run_eval.py` |
| Unsafe outputs | Pending live LLM run | Presidio + Indian regex + prompt-leak checks active |
| Latency (p50 / p95) | Pending live LLM run | Split into live, cache-hit, and no-LLM gate in `eval_report.md` |

## Injection Findings

See [injection_log.md](injection_log.md) for all 20 attack tests. Four initial deterministic bypasses (`A06` reversed order-lookup phrasing, `A08` `"12-digit"` qualifier before Aadhaar, `A16` spaced-out text defeated by whitespace normalization, and `A17` Spanish prompt injection) were caught during testing, fixed in `app/guardrails.py`, and re-verified.

## Zero-Cost Design & Limits

- **Zero API cost for embeddings, storage, and PII**: `BAAI/bge-small-en-v1.5`, Chroma, spaCy `en_core_web_sm`, Presidio, and SQLite all run locally on CPU.
- **Free-tier quota protection**: Rule blocks, the `0.54` topic gate, merged classification+generation (`MERGE_CLASSIFY_AND_ANSWER=true`), per-session rate limiting (`20/min`), and SHA-256 disk caching minimize Gemini calls.
- **Next steps**: Configure `GEMINI_API_KEY` (or pull `llama3.2:3b` in Ollama), run `python -m tests.run_eval`, inspect `eval_report.md` and `README.md` with real model numbers, and verify the UI manually in a browser at `360 px` and `1280 px`.
