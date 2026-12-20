"""Entrypoint for Hugging Face Spaces (Gradio SDK free tier) serving the custom FastAPI app."""

from __future__ import annotations

import os

# Avoid CUDA/NVML probes on CPU or ZeroGPU containers before torch loads
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from pathlib import Path
import subprocess
import sys
import threading

from fastapi.responses import JSONResponse
import uvicorn

from app.config import get_settings
from app.main import app
from app.retrieval import _get_collection

_STARTED = False


def _attach_gradio_health_endpoints() -> None:
    """Attach Gradio's /config and /_gradio routes so sdk:gradio health checks pass while / stays custom."""
    try:
        import gradio as gr

        with gr.Blocks(title="Tiffinly Support Desk") as demo:
            gr.Markdown("Tiffinly Support Desk API is active at `/` and `/admin`.")

        config_payload = demo.get_config_file()

        @app.get("/config")
        def gradio_config() -> JSONResponse:
            return JSONResponse(config_payload)

        @app.get("/info")
        @app.get("/gradio_api/info")
        def gradio_info() -> JSONResponse:
            return JSONResponse({"named_endpoints": {}, "unnamed_endpoints": {}})

        gr.mount_gradio_app(app, demo, path="/_gradio")
        print("[server] Attached Gradio compatibility routes (/config, /_gradio).", flush=True)
    except Exception as exc:
        print(f"[server] Gradio compatibility attach skipped: {exc}", flush=True)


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
    _attach_gradio_health_endpoints()
    threading.Thread(target=_warmup_background, daemon=True).start()
    port = int(os.environ.get("PORT", "7860"))
    print(f"[server] Starting Uvicorn on 0.0.0.0:{port} (__name__={__name__})", flush=True)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        access_log=True,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__" or os.environ.get("SPACE_ID"):
    start_server()
