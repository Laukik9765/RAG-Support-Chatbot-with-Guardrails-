"""Entrypoint for Hugging Face Spaces (Gradio SDK free tier) serving the custom FastAPI app."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading

import uvicorn

from app.config import get_settings
from app.main import app
from app.retrieval import _get_collection

_STARTED = False


def _ensure_spacy_model() -> None:
    try:
        import spacy

        spacy.load("en_core_web_sm")
    except Exception:
        print("[server] Downloading spaCy en_core_web_sm...", flush=True)
        subprocess.run(
            [sys.executable, "-m", "spacy", "download", "en_core_web_sm"],
            check=False,
        )


def _warmup_background() -> None:
    try:
        _ensure_spacy_model()
        cfg = get_settings()
        chroma_dir = Path(cfg.chroma_path)
        if not chroma_dir.exists() or not any(chroma_dir.iterdir()):
            print("[server] Building Chroma index in background...", flush=True)
            _get_collection(cfg)
            print("[server] Chroma index ready.", flush=True)
    except Exception as exc:
        print(f"[server] Background warmup error: {exc}", flush=True)


def start_server() -> None:
    """Warm up models in the background and bind Uvicorn immediately on port 7860."""
    global _STARTED
    if _STARTED:
        return
    _STARTED = True
    threading.Thread(target=_warmup_background, daemon=True).start()
    port = int(os.environ.get("PORT", "7860"))
    print(f"[server] Starting Uvicorn on 0.0.0.0:{port} (__name__={__name__})", flush=True)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__" or os.environ.get("SPACE_ID"):
    start_server()
