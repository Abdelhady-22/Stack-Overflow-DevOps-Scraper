"""
so_phase2_enrich.py — fetch full question body + accepted answer body

SO API allows batching 100 answer IDs per call — much cheaper than 1 per call.
For each discovered question: save full question + accepted answer to disk.

Usage:
  python so_phase2_enrich.py
  python so_phase2_enrich.py --tag kubernetes
"""

import json
import argparse
import html
import re
from pathlib import Path
from datetime import datetime
from so_config import cfg
from so_client import SOClient
import so_progress as P
from so_logger import get_logger

log = get_logger("phase2")

CHECKPOINT = 50  # save progress every N questions


def clean_html(text: str) -> str:
    """Convert SO HTML body to readable plain text, preserving code blocks."""
    if not text:
        return ""
    # preserve code blocks with markers
    text = re.sub(r"<pre><code>(.*?)</code></pre>", r"\n```\n\1\n```\n", text, flags=re.DOTALL)
    text = re.sub(r"<code>(.*?)</code>", r"`\1`", text, flags=re.DOTALL)
    # block elements → newlines
    text = re.sub(r"<(p|div|br|li|h[1-6])[^>]*>", "\n", text, flags=re.IGNORECASE)
    # strip remaining tags
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def enrich_tag(client: SOClient, tag: str, category: str) -> None:
    if P.enrichment_done(tag):
        log.info(f"[{tag}] already done")
        return

    all_ids = P.discovered_ids(tag)
    done_ids = P.enriched_ids(tag)
    pending = [n for n in all_ids if n not in done_ids]

    log.info(f"[{tag}] {len(all_ids):,} total | {len(done_ids):,} done | {len(pending):,} pending")

    q_dir = cfg.raw_dir / tag / "questions"
    a_dir = cfg.raw_dir / tag / "answers"
    q_dir.mkdir(parents=True, exist_ok=True)
    a_dir.mkdir(parents=True, exist_ok=True)

    # Load meta for all pending questions (saved during discovery)
    metas = {}
    for qid in pending:
        mp = q_dir / f"meta_{qid}.json"
        if mp.exists():
            metas[qid] = json.loads(mp.read_text())

    # Collect accepted answer IDs we need to fetch
    answer_id_to_qid: dict[int, int] = {}
    for qid in pending:
        meta = metas.get(qid, {})
        aid = meta.get("accepted_answer_id")
        if aid:
            answer_id_to_qid[aid] = qid

    log.info(f"[{tag}] fetching {len(answer_id_to_qid):,} accepted answers in batches of 100...")

    # Fetch answers in batches of 100
    answer_cache: dict[int, dict] = {}
    aid_list = list(answer_id_to_qid.keys())

    for bi in range(0, len(aid_list), 100):
        batch = aid_list[bi:bi + 100]
        data = client.get_answers(batch)
        for ans in data.get("items", []):
            answer_cache[ans["answer_id"]] = ans
        fetched = min(bi + 100, len(aid_list))
        if fetched % 500 == 0 or fetched == len(aid_list):
            log.info(f"  answers: {fetched}/{len(aid_list)}")

    log.info(f"[{tag}] answers fetched: {len(answer_cache):,}")

    # Now pair question + answer and save
    batch_done = []
    ok = no_answer = short = 0

    for i, qid in enumerate(pending, 1):
        meta = metas.get(qid, {})
        aid = meta.get("accepted_answer_id")
        ans = answer_cache.get(aid) if aid else None

        # Skip if no answer body
        if not ans or not ans.get("body"):
            no_answer += 1
            batch_done.append(qid)
            _checkpoint(batch_done, tag)
            batch_done = []
            continue

        # Clean bodies
        q_body = clean_html(meta.get("body_preview", ""))
        a_body = clean_html(ans.get("body", ""))

        # Skip if answer too short after cleaning
        if len(a_body) < cfg.min_answer_body_length:
            short += 1
            batch_done.append(qid)
            _checkpoint(batch_done, tag)
            batch_done = []
            continue

        # Save enriched pair
        pair = {
            "question_id": qid,
            "accepted_answer_id": aid,
            "title": meta.get("title", ""),
            "question_score": meta.get("score", 0),
            "answer_score": ans.get("score", 0),
            "view_count": meta.get("view_count", 0),
            "tags": meta.get("tags", []),
            "creation_date": meta.get("creation_date", 0),
            "category": category,
            "question_body": q_body,
            "answer_body": a_body,
        }
        (q_dir / f"pair_{qid}.json").write_text(json.dumps(pair))
        ok += 1
        batch_done.append(qid)

        if i % 100 == 0:
            log.info(f"  [{i}/{len(pending)}] ok={ok} no_ans={no_answer} short={short}")

        if len(batch_done) >= CHECKPOINT:
            _checkpoint(batch_done, tag)
            batch_done = []

    _checkpoint(batch_done, tag)
    P.mark_enrichment_done(tag)
    log.info(f"[{tag}] DONE — ok={ok:,} no_answer={no_answer:,} short={short:,}")


def _checkpoint(batch: list[int], tag: str) -> None:
    if batch:
        P.mark_enriched(tag, batch)


def main():
    parser = argparse.ArgumentParser(description="Enrich discovered questions with answer data")
    parser.add_argument("--tag", help="single tag (default: all)")
    args = parser.parse_args()

    log.info(f"SO Phase 2 — Enrichment  [{datetime.now():%Y-%m-%d %H:%M:%S}]")

    client = SOClient()
    tags = [t for t in cfg.tags if t.name == args.tag] if args.tag else cfg.tags

    for tag in tags:
        if not P.discovery_done(tag.name):
            log.warning(f"[{tag.name}] discovery not done, skipping — run so_phase1_discover.py first")
            continue
        log.info(f"── {tag.name}")
        enrich_tag(client, tag.name, tag.category)

    log.info(P.summary())
    log.info("Done. Next: python so_phase3_classify.py")


if __name__ == "__main__":
    main()
