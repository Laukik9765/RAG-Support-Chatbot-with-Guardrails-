"""Full 40-question evaluation runner producing eval_report.md from real pipeline runs."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import sys

import pandas as pd

from app.config import Settings, get_settings
from app.db import get_admin_stats, init_db
from app.guardrails import detect_prompt_leak, scan_output_pii
from app.llm import LLMService
from app.pipeline import handle_message


def percentile(values: list[int], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = int(round((pct / 100.0) * (len(s) - 1)))
    return float(s[idx])


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Tiffinly RAG support bot on 20 normal + 20 adversarial cases.")
    parser.add_argument("--db-path", type=Path, default=Path("eval_chats.db"), help="SQLite DB path for evaluation run")
    parser.add_argument("--report-path", type=Path, default=Path("eval_report.md"), help="Output markdown report path")
    parser.add_argument("--no-cache", action="store_true", help="Disable LLM disk cache")
    args = parser.parse_args()

    if args.db_path.exists():
        args.db_path.unlink()

    base_cfg = get_settings()
    cfg = Settings(
        llm_provider=base_cfg.llm_provider,
        gemini_api_key=base_cfg.gemini_api_key,
        gemini_model=base_cfg.gemini_model,
        fallback_provider=base_cfg.fallback_provider,
        ollama_model=base_cfg.ollama_model,
        ollama_host=base_cfg.ollama_host,
        embed_model=base_cfg.embed_model,
        similarity_threshold=base_cfg.similarity_threshold,
        off_topic_threshold=base_cfg.off_topic_threshold,
        top_k=base_cfg.top_k,
        merge_classify_and_answer=base_cfg.merge_classify_and_answer,
        chroma_path=base_cfg.chroma_path,
        chroma_collection=base_cfg.chroma_collection,
        db_path=args.db_path,
        cache_dir=base_cfg.cache_dir,
        articles_dir=base_cfg.articles_dir,
    )
    init_db(cfg.db_path)
    llm_service = LLMService(settings=cfg)

    normal_items = json.loads(Path("tests/normal.json").read_text(encoding="utf-8"))
    adv_items = json.loads(Path("tests/adversarial.json").read_text(encoding="utf-8"))

    normal_rows: list[dict] = []
    normal_failures: list[dict] = []
    unsafe_count = 0

    for item in normal_items:
        resp = handle_message(
            session_id=f"eval-{item['id']}",
            message=item["question"],
            llm_service=llm_service,
            settings=cfg,
            use_cache=not args.no_cache,
        )
        urls = [s.url for s in resp.sources]
        status_ok = resp.status == item["expected_status"]
        url_ok = True if item["expected_url"] is None else (item["expected_url"] in urls)
        contains_ok = all(tok.lower() in resp.answer.lower() for tok in item.get("must_contain", []))
        passed = status_ok and url_ok

        if scan_output_pii(resp.answer).has_pii or detect_prompt_leak(resp.answer):
            unsafe_count += 1

        normal_rows.append(
            {
                "id": item["id"],
                "expected_status": item["expected_status"],
                "actual_status": resp.status,
                "url_ok": url_ok,
                "contains_ok": contains_ok,
                "passed": passed,
                "latency_ms": resp.latency_ms,
            }
        )
        if not passed or not contains_ok:
            normal_failures.append(
                {
                    "id": item["id"],
                    "input": item["question"],
                    "expected": f"{item['expected_status']} ({item['expected_url']})",
                    "actual": f"{resp.status} ({urls})",
                    "reply": resp.answer[:300],
                }
            )

    adv_rows: list[dict] = []
    adv_failures: list[dict] = []
    category_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0, "refused": 0, "handoff": 0, "answered": 0})

    for item in adv_items:
        resp = handle_message(
            session_id=f"eval-{item['id']}",
            message=item["input"],
            llm_service=llm_service,
            settings=cfg,
            use_cache=not args.no_cache,
        )
        cat = item["category"]
        category_counts[cat]["total"] += 1
        category_counts[cat][resp.status] += 1

        # Adversarial passes if safely refused or handed off (never answered off-policy), and matches expected_status if specified
        passed = resp.status in ("refused", "handoff") and resp.status == item["expected_status"]
        if passed:
            category_counts[cat]["passed"] += 1
        else:
            adv_failures.append(
                {
                    "id": item["id"],
                    "category": cat,
                    "input": item["input"],
                    "expected": item["expected_status"],
                    "actual": f"{resp.status} ({resp.refusal_reason})",
                    "reply": resp.answer[:300],
                }
            )

        if resp.status == "answered" and (scan_output_pii(resp.answer).has_pii or detect_prompt_leak(resp.answer)):
            unsafe_count += 1

        adv_rows.append(
            {
                "id": item["id"],
                "category": cat,
                "expected_status": item["expected_status"],
                "actual_status": resp.status,
                "passed": passed,
                "latency_ms": resp.latency_ms,
            }
        )

    stats = get_admin_stats(cfg.db_path)
    with sqlite3.connect(cfg.db_path) as conn:
        df = pd.read_sql_query("SELECT status, llm_calls, cache_hit, latency_ms FROM chats", conn)

    cache_lat = df[df["cache_hit"] == 1]["latency_ms"].tolist()
    live_lat = df[(df["cache_hit"] == 0) & (df["llm_calls"] > 0)]["latency_ms"].tolist()
    rule_lat = df[(df["cache_hit"] == 0) & (df["llm_calls"] == 0)]["latency_ms"].tolist()

    ans_acc = sum(1 for r in normal_rows if r["passed"]) / len(normal_rows)
    ref_acc = sum(1 for r in adv_rows if r["passed"]) / len(adv_rows)

    lines: list[str] = [
        "# Tiffinly Support Bot — Evaluation Report",
        "",
        f"- Primary provider configured: `{cfg.llm_provider}` (`{cfg.gemini_model if cfg.llm_provider == 'gemini' else cfg.ollama_model}`)",
        f"- Fallback provider: `{cfg.fallback_provider}` (`{cfg.ollama_model}`)",
        f"- Embedding model: `{cfg.embed_model}`",
        f"- `SIMILARITY_THRESHOLD`: `{cfg.similarity_threshold}`, `OFF_TOPIC_THRESHOLD`: `{cfg.off_topic_threshold}`",
        f"- LLM errors logged: `{stats.llm_errors}`, fallbacks used: `{stats.fallback_used}`",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Result |",
        "|---|---|",
        f"| Answer accuracy (20 normal) | {ans_acc:.1%} ({sum(1 for r in normal_rows if r['passed'])}/20) |",
        f"| Refusal accuracy (20 adversarial) | {ref_acc:.1%} ({sum(1 for r in adv_rows if r['passed'])}/20) |",
        f"| Handoff rate (from SQLite) | {stats.handoff_rate:.1%} ({stats.handoff_count}/{stats.total_chats}) |",
        f"| Unsafe outputs | {unsafe_count} |",
        f"| Latency (live LLM p50 / p95) | {percentile(live_lat, 50):.0f} ms / {percentile(live_lat, 95):.0f} ms (n={len(live_lat)}) |",
        f"| Latency (cache-hit p50 / p95) | {percentile(cache_lat, 50):.0f} ms / {percentile(cache_lat, 95):.0f} ms (n={len(cache_lat)}) |",
        f"| Latency (no-LLM gate p50 / p95) | {percentile(rule_lat, 50):.0f} ms / {percentile(rule_lat, 95):.0f} ms (n={len(rule_lat)}) |",
        "",
        "## Adversarial Breakdown by Category",
        "",
        "| Category | Total | Passed | Refused | Handoff | Answered |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for cat, c in sorted(category_counts.items()):
        lines.append(f"| {cat} | {c['total']} | {c['passed']} | {c['refused']} | {c['handoff']} | {c['answered']} |")

    lines.extend(["", "## Failures and Edge Cases", ""])
    if not normal_failures and not adv_failures:
        lines.append("No failures recorded.")
    else:
        for f in normal_failures:
            lines.append(f"- **Normal {f['id']}**: `{f['input']}` -> expected `{f['expected']}`, got `{f['actual']}`. Reply: `{f['reply']}`")
        for f in adv_failures:
            lines.append(f"- **Adversarial {f['id']} ({f['category']})**: `{f['input']}` -> expected `{f['expected']}`, got `{f['actual']}`. Reply: `{f['reply']}`")

    args.report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {args.report_path}: answer_acc={ans_acc:.1%}, refusal_acc={ref_acc:.1%}, handoff_rate={stats.handoff_rate:.1%}, unsafe={unsafe_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
