"""
so_phase1_discover.py — discover candidate SO question IDs per tag

Pages through each tag, saves question IDs that pass basic filters.
All raw pages saved to disk for inspection.

Usage:
  python so_phase1_discover.py
  python so_phase1_discover.py --tag kubernetes
"""

import json
import argparse
import html
import re
from pathlib import Path
from datetime import datetime
from so_config import cfg, Tag
from so_client import SOClient
import so_progress as P
from so_logger import get_logger

log = get_logger("phase1")


def strip_html(text: str) -> str:
    """Remove HTML tags from SO bodies (they use HTML, not markdown)."""
    text = re.sub(r"<code>(.*?)</code>", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"<pre>(.*?)</pre>", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text).strip()


def passes_filter(q: dict) -> tuple[bool, str]:
    """Quick filter on discovery data — no extra API call needed."""
    # must have accepted answer
    if cfg.require_accepted_answer and not q.get("accepted_answer_id"):
        return False, "no_accepted_answer"

    # score threshold
    if q.get("score", 0) < cfg.min_question_score:
        return False, f"low_score:{q.get('score', 0)}"

    # must have a body
    body = strip_html(q.get("body") or "")
    if len(body) < cfg.min_question_body_length:
        return False, f"short_body:{len(body)}"

    # must not be closed as off-topic / duplicate
    closed_reason = q.get("closed_reason", "")
    if closed_reason in ("duplicate", "off-topic"):
        return False, f"closed:{closed_reason}"

    return True, ""


def discover_tag(client: SOClient, tag: str) -> None:
    if P.discovery_done(tag):
        n = len(P.discovered_ids(tag))
        log.info(f"[{tag}] already done ({n:,} found)")
        return

    raw_dir = cfg.raw_dir / tag / "discovery"
    raw_dir.mkdir(parents=True, exist_ok=True)

    start_page = P.last_page(tag) + 1
    if start_page > 1:
        log.info(f"[{tag}] resuming from page {start_page}")

    total_seen = total_kept = 0
    max_q = cfg.max_per_tag or float("inf")

    page = start_page
    while total_kept < max_q:
        data = client.get_questions(tag, page)
        items = data.get("items", [])
        if not items:
            break

        # save raw page
        (raw_dir / f"page_{page:04d}.json").write_text(json.dumps(items))

        page_kept = []
        for q in items:
            total_seen += 1
            ok, reason = passes_filter(q)
            if ok:
                total_kept += 1
                page_kept.append(q["question_id"])
                # save slim metadata alongside discovery
                slim = {
                    "question_id": q["question_id"],
                    "accepted_answer_id": q.get("accepted_answer_id"),
                    "title": q.get("title", ""),
                    "score": q.get("score", 0),
                    "answer_count": q.get("answer_count", 0),
                    "view_count": q.get("view_count", 0),
                    "tags": q.get("tags", []),
                    "creation_date": q.get("creation_date", 0),
                    "body_preview": strip_html(q.get("body") or "")[:300],
                }
                meta_path = cfg.raw_dir / tag / "questions" / f"meta_{q['question_id']}.json"
                meta_path.parent.mkdir(parents=True, exist_ok=True)
                meta_path.write_text(json.dumps(slim))

        P.save_page(tag, page, page_kept)
        has_more = data.get("has_more", False)
        quota = data.get("quota_remaining", "?")

        log.info(
            f"[{tag}] page={page:4d} | seen={total_seen:6d} kept={total_kept:5d} | "
            f"quota={quota} | has_more={has_more}"
        )

        if not has_more or total_kept >= max_q:
            break
        page += 1

    P.mark_discovery_done(tag, total_kept)
    log.info(f"[{tag}] DONE — kept={total_kept:,} from {total_seen:,} seen")


def main():
    parser = argparse.ArgumentParser(description="Discover candidate SO question IDs per tag")
    parser.add_argument("--tag", help="single tag to scrape (default: all from config)")
    args = parser.parse_args()

    log.info(f"SO Phase 1 — Discovery  [{datetime.now():%Y-%m-%d %H:%M:%S}]")
    log.info(f"API key: {'set' if cfg.key else 'NOT SET (300 req/day limit)'}")
    log.info(f"Tags: {len(cfg.tags)}")

    client = SOClient()
    tags = [t for t in cfg.tags if t.name == args.tag] if args.tag else cfg.tags

    for tag in tags:
        log.info(f"── {tag.name}  (category: {tag.category})")
        discover_tag(client, tag.name)

    log.info(P.summary())
    log.info("Done. Next: python so_phase2_enrich.py")


if __name__ == "__main__":
    main()
