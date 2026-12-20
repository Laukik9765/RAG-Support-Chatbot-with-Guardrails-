FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/app/.hf_cache \
    TOKENIZERS_PARALLELISM=false \
    PORT=7860

WORKDIR /app

# Install CPU-only PyTorch first so sentence-transformers does not pull multi-GB CUDA libraries
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    python -m spacy download en_core_web_sm

COPY app ./app
COPY data ./data
COPY static ./static
COPY pyproject.toml .env.example ./

# Pre-download the local embedding model and build the Chroma index during image build
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5')" && \
    python -m app.ingest

# Ensure runtime directories (.cache, chats.db, chroma_db) are writable by non-root HF Spaces UID 1000
RUN mkdir -p /app/.cache /app/chroma_db && chmod -R 777 /app

EXPOSE 7860

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers --forwarded-allow-ips='*'"]
