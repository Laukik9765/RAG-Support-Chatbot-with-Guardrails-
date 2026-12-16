"""Article chunking, local BGE embedding, and idempotent Chroma indexing."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import chromadb
import yaml
from sentence_transformers import SentenceTransformer

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_EMBEDDER_CACHE: dict[str, SentenceTransformer] = {}
MAX_CHUNK_WORDS = 350
OVERLAP_WORDS = 45


def get_embedder(model_name: str | None = None) -> SentenceTransformer:
    """Return a cached SentenceTransformer instance for local embeddings."""
    name = model_name or get_settings().embed_model
    if name not in _EMBEDDER_CACHE:
        try:
            _EMBEDDER_CACHE[name] = SentenceTransformer(name, local_files_only=True)
        except Exception:
            _EMBEDDER_CACHE[name] = SentenceTransformer(name)
    return _EMBEDDER_CACHE[name]


def parse_article(path: Path) -> tuple[dict[str, Any], str]:
    """Parse YAML front matter and Markdown body from an article file."""
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise ValueError(f"Missing YAML front matter in {path}")
    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise ValueError(f"Malformed YAML front matter in {path}")
    meta = yaml.safe_load(parts[1]) or {}
    body = parts[2].strip()
    return meta, body


def _split_long_section(text: str, max_words: int = MAX_CHUNK_WORDS, overlap_words: int = OVERLAP_WORDS) -> list[str]:
    """Split a long section on paragraph boundaries with a small word overlap."""
    words = text.split()
    if len(words) <= max_words:
        return [text.strip()]

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    current_paras: list[str] = []
    current_words = 0

    for para in paragraphs:
        para_words = len(para.split())
        if current_paras and current_words + para_words > max_words:
            chunk_text = "\n\n".join(current_paras)
            chunks.append(chunk_text)
            tail_words = chunk_text.split()[-overlap_words:]
            overlap_text = " ".join(tail_words)
            current_paras = [overlap_text, para] if overlap_text else [para]
            current_words = len(overlap_text.split()) + para_words
        else:
            current_paras.append(para)
            current_words += para_words

    if current_paras:
        chunks.append("\n\n".join(current_paras))
    return chunks


def chunk_article(path: Path) -> list[dict[str, Any]]:
    """Split one Markdown article into heading-scoped chunks with metadata."""
    meta, body = parse_article(path)
    title = str(meta.get("title", path.stem)).strip()
    url = str(meta.get("url", "")).strip()
    category = str(meta.get("category", "general")).strip()

    # Split body into ## sections while keeping each heading
    sections = re.split(r"(?m)^##\s+", body)
    parsed_sections: list[tuple[str, str]] = []
    for idx, section in enumerate(sections):
        section = section.strip()
        if not section:
            continue
        if idx == 0 and not body.lstrip().startswith("## "):
            parsed_sections.append(("Overview", section))
        else:
            lines = section.splitlines()
            heading = lines[0].strip()
            content = "\n".join(lines[1:]).strip()
            if content:
                parsed_sections.append((heading, content))

    chunks: list[dict[str, Any]] = []
    slug = path.stem
    seq = 0
    for heading, content in parsed_sections:
        for piece in _split_long_section(content):
            seq += 1
            chunk_id = f"{slug}__c{seq}"
            prefixed_text = f"{title} > {heading}\n{piece}"
            chunks.append(
                {
                    "chunk_id": chunk_id,
                    "text": prefixed_text,
                    "title": title,
                    "url": url,
                    "category": category,
                    "heading": heading,
                }
            )
    return chunks


def build_index(settings: Settings | None = None) -> int:
    """Rebuild the persistent Chroma collection from all articles in data/articles."""
    cfg = settings or get_settings()
    article_files = sorted(Path(cfg.articles_dir).glob("*.md"))
    if not article_files:
        raise RuntimeError(f"No markdown articles found in {cfg.articles_dir}")

    all_chunks: list[dict[str, Any]] = []
    for file_path in article_files:
        all_chunks.extend(chunk_article(file_path))

    embedder = get_embedder(cfg.embed_model)
    texts = [c["text"] for c in all_chunks]
    # BGE documents are NOT prefixed (only queries are prefixed)
    embeddings = embedder.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()

    cfg.chroma_path.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(cfg.chroma_path))
    existing = [col.name for col in client.list_collections()]
    if cfg.chroma_collection in existing:
        client.delete_collection(cfg.chroma_collection)

    collection = client.create_collection(
        name=cfg.chroma_collection,
        metadata={"hnsw:space": "cosine"},
    )

    collection.add(
        ids=[c["chunk_id"] for c in all_chunks],
        documents=texts,
        embeddings=embeddings,
        metadatas=[
            {
                "title": c["title"],
                "url": c["url"],
                "category": c["category"],
                "heading": c["heading"],
                "chunk_id": c["chunk_id"],
            }
            for c in all_chunks
        ],
    )
    return len(all_chunks)


if __name__ == "__main__":
    count = build_index()
    print(f"Indexed {count} chunks into Chroma collection '{get_settings().chroma_collection}'.")
