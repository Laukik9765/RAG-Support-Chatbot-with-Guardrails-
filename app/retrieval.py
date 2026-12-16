"""Chroma retrieval with BGE query prefixing and cosine similarity scoring."""

from __future__ import annotations

import chromadb

from app.config import Settings, get_settings
from app.ingest import get_embedder
from app.schemas import Chunk

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

_COLLECTION_CACHE: dict[str, chromadb.Collection] = {}


def _get_collection(cfg: Settings) -> chromadb.Collection:
    key = f"{cfg.chroma_path}::{cfg.chroma_collection}"
    if key not in _COLLECTION_CACHE:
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
    result = collection.query(
        query_embeddings=[query_vec],
        n_results=k,
        include=["documents", "metadatas", "distances"],
    )

    docs = result.get("documents", [[]])[0]
    metas = result.get("metadatas", [[]])[0]
    dists = result.get("distances", [[]])[0]
    ids = result.get("ids", [[]])[0]

    chunks: list[Chunk] = []
    for chunk_id, doc, meta, dist in zip(ids, docs, metas, dists):
        similarity = max(0.0, min(1.0, 1.0 - float(dist)))
        chunks.append(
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
    chunks.sort(key=lambda c: c.similarity, reverse=True)
    return chunks


def top_similarity(chunks: list[Chunk]) -> float:
    """Return the highest cosine similarity among retrieved chunks, or 0.0 if empty."""
    if not chunks:
        return 0.0
    return max(c.similarity for c in chunks)
