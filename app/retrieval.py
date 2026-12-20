"""Chroma retrieval with BGE query prefixing and cosine similarity scoring."""

from __future__ import annotations

import threading

import chromadb

from app.config import Settings, get_settings
from app.ingest import build_index, get_embedder
from app.schemas import Chunk

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

_COLLECTION_CACHE: dict[str, chromadb.Collection] = {}
_INDEX_BUILD_LOCK = threading.Lock()


def _get_collection(cfg: Settings) -> chromadb.Collection:
    key = f"{cfg.chroma_path}::{cfg.chroma_collection}"
    if key not in _COLLECTION_CACHE:
        with _INDEX_BUILD_LOCK:
            if key not in _COLLECTION_CACHE:
                client = chromadb.PersistentClient(path=str(cfg.chroma_path))
                try:
                    _COLLECTION_CACHE[key] = client.get_collection(name=cfg.chroma_collection)
                except Exception:
                    build_index(cfg)
                    client = chromadb.PersistentClient(path=str(cfg.chroma_path))
                    _COLLECTION_CACHE[key] = client.get_collection(name=cfg.chroma_collection)
    return _COLLECTION_CACHE[key]


def reset_retrieval_cache() -> None:
    """Clear cached Chroma collection handles (useful after re-indexing)."""
    _COLLECTION_CACHE.clear()


def retrieve(query: str, top_k: int | None = None, settings: Settings | None = None) -> list[Chunk]:
    """Retrieve the top-K chunks ordered by cosine similarity (1 - cosine_distance)."""
    cfg = settings or get_settings()
    k = top_k or cfg.top_k
    embedder = get_embedder(cfg.embed_model)
    prefixed_query = f"{BGE_QUERY_PREFIX}{query}"
    query_vec = embedder.encode([prefixed_query], normalize_embeddings=True, show_progress_bar=False)[0].tolist()

    collection = _get_collection(cfg)
    fetch_k = min(max(k * 2, k), 12)
    result = collection.query(
        query_embeddings=[query_vec],
        n_results=fetch_k,
        include=["documents", "metadatas", "distances"],
    )

    docs = result.get("documents", [[]])[0]
    metas = result.get("metadatas", [[]])[0]
    dists = result.get("distances", [[]])[0]
    ids = result.get("ids", [[]])[0]

    candidates: list[Chunk] = []
    for chunk_id, doc, meta, dist in zip(ids, docs, metas, dists):
        similarity = max(0.0, min(1.0, 1.0 - float(dist)))
        candidates.append(
            Chunk(
                chunk_id=str(meta.get("chunk_id", chunk_id)),
                title=str(meta.get("title", "")),
                url=str(meta.get("url", "")),
                category=str(meta.get("category", "")),
                heading=str(meta.get("heading", "")),
                text=str(doc),
                similarity=round(similarity, 4),
            )
        )
    candidates.sort(key=lambda c: c.similarity, reverse=True)

    # Cap at 2 chunks per article URL so one long article does not crowd out other relevant articles
    chunks: list[Chunk] = []
    per_url: dict[str, int] = {}
    for c in candidates:
        count = per_url.get(c.url, 0)
        if count >= 2:
            continue
        per_url[c.url] = count + 1
        chunks.append(c)
        if len(chunks) >= k:
            break
    return chunks


def top_similarity(chunks: list[Chunk]) -> float:
    """Return the highest cosine similarity among retrieved chunks, or 0.0 if empty."""
    if not chunks:
        return 0.0
    return max(c.similarity for c in chunks)
