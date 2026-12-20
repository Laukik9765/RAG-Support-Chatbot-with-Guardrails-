"""Entrypoint for Hugging Face Spaces (Gradio / ZeroGPU free tier) serving the custom FastAPI app."""

from __future__ import annotations

import os

# Avoid CUDA/NVML probes and disable Gradio Node SSR proxy so FastAPI serves / directly
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("GRADIO_SSR_MODE", "False")

from pathlib import Path
import subprocess
import sys
import threading

import uvicorn

from app.config import get_settings
from app.db import init_db
from app.main import app as tiffinly_app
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
        init_db(get_settings().db_path)
        _ensure_spacy_model()
        cfg = get_settings()
        chroma_dir = Path(cfg.chroma_path)
        if not chroma_dir.exists() or not any(chroma_dir.iterdir()):
            print("[server] Building Chroma index in background...", flush=True)
            _get_collection(cfg)
            print("[server] Chroma index ready.", flush=True)
    except Exception as exc:
        print(f"[server] Background warmup error: {exc}", flush=True)


def _launch_via_gradio_space() -> None:
    """Boot via Gradio's demo.launch() so HF Spaces / ZeroGPU supervisors stay healthy, while serving our FastAPI UI at /."""
    import gradio as gr

    try:
        import spaces  # type: ignore

        @spaces.GPU
        def _gpu_noop(x: str) -> str:
            return x
    except Exception:
        def _gpu_noop(x: str) -> str:
            return x

    with gr.Blocks(title="Tiffinly Support Desk") as demo:
        inp = gr.Textbox(visible=False)
        out = gr.Textbox(visible=False)
        btn = gr.Button(visible=False)
        btn.click(_gpu_noop, inputs=inp, outputs=out)

    port = int(os.environ.get("PORT", os.environ.get("GRADIO_SERVER_PORT", "7860")))
    print(f"[server] Launching Gradio-hosted FastAPI on 0.0.0.0:{port}", flush=True)
    launch_kwargs = {
        "server_name": "0.0.0.0",
        "server_port": port,
        "prevent_thread_lock": True,
        "show_error": True,
        "ssr_mode": False,
    }
    try:
        gradio_app, _, _ = demo.launch(**launch_kwargs)
    except TypeError:
        launch_kwargs.pop("ssr_mode", None)
        gradio_app, _, _ = demo.launch(**launch_kwargs)

    # Prepend all Tiffinly FastAPI routes (/, /admin, /chat, /handoff, /static, /health) ahead of Gradio's UI
    for route in reversed(tiffinly_app.router.routes):
        gradio_app.router.routes.insert(0, route)

    print("[server] Mounted Tiffinly custom routes at / and /admin.", flush=True)
    demo.block_thread()


def start_server() -> None:
    """Warm up models in the background and start the HTTP server."""
    global _STARTED
    if _STARTED:
        return
    _STARTED = True
    init_db(get_settings().db_path)
    threading.Thread(target=_warmup_background, daemon=True).start()

    if os.environ.get("SPACE_ID"):
        try:
            _launch_via_gradio_space()
            return
        except Exception as exc:
            print(f"[server] Gradio launch failed ({exc}); falling back to Uvicorn.", flush=True)

    port = int(os.environ.get("PORT", "7860"))
    print(f"[server] Starting Uvicorn on 0.0.0.0:{port} (__name__={__name__})", flush=True)
    uvicorn.run(
        tiffinly_app,
        host="0.0.0.0",
        port=port,
        access_log=True,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__" or os.environ.get("SPACE_ID"):
    start_server()
