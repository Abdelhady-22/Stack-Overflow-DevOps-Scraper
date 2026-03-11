"""
so_phase3_classify.py — classify enriched Q&A pairs

Layer 1: rule-based (score, length, answer quality)
Layer 2: LLM batch classify (devops incident vs general programming question)

Usage:
  python so_phase3_classify.py
  python so_phase3_classify.py --tag kubernetes
"""

import json
import argparse
import re
from pathlib import Path
from datetime import datetime
from so_config import cfg
import so_llm as llm
from so_logger import get_logger

log = get_logger("phase3")


# Signals that suggest a real operational problem (not a programming question)
INFRA_SIGNALS = [
    r"kubectl", r"helm", r"docker", r"container", r"pod", r"node", r"cluster",
    r"service", r"deployment", r"ingress", r"namespace", r"configmap", r"secret",
    r"oomkilled", r"crashloop", r"imagepull", r"pending", r"evict",
    r"connection refused", r"timeout", r"unreachable", r"502", r"503", r"504",
    r"out of memory", r"disk full", r"high cpu", r"high memory", r"cpu spike",
    r"replication", r"replica", r"failover", r"downtime", r"outage",
    r"pipeline fail", r"ci fail", r"build fail", r"deploy fail",
]

# Signals that suggest a pure coding question — not operational
CODE_SIGNALS = [
    r"how to write", r"how to implement", r"syntax error", r"compile error",
    r"import error", r"undefined variable", r"type error", r"null pointer",
    r"algorithm", r"data structure", r"regex", r"how to parse",
    r"best practice", r"design pattern", r"code review",
]


def rule_filter(pair: dict) -> tuple[bool, str]:
    """Apply rule-based filters. Returns (keep, reason)."""
    q_score = pair.get("question_score", 0)
    a_score = pair.get("answer_score", 0)
    q_body = pair.get("question_body", "")
    a_body = pair.get("answer_body", "")

    if a_score < cfg.min_answer_score:
        return False, f"low_answer_score:{a_score}"
    if len(q_body) < cfg.min_question_body_length:
        return False, f"short_question:{len(q_body)}"
    if len(a_body) < cfg.min_answer_body_length:
        return False, f"short_answer:{len(a_body)}"

    text = (q_body + " " + a_body).lower()

    # reject if mostly code-only signals with no infra signals
    infra_hits = sum(1 for p in INFRA_SIGNALS if re.search(p, text))
    code_hits = sum(1 for p in CODE_SIGNALS if re.search(p, text))

    if infra_hits == 0 and code_hits >= 2:
        return False, "code_question_no_infra"

    return True, ""


def llm_classify(pairs: list[dict]) -> list[dict]:
    """Send a batch of Q&A pairs to the LLM for classification."""
    blocks = []
    for i, p in enumerate(pairs, 1):
        q_preview = (p.get("question_body") or "")[:400].replace("\n", " ")
        a_preview = (p.get("answer_body") or "")[:300].replace("\n", " ")
        blocks.append(
            f"Pair {i}:\nID: {p['question_id']}\nTitle: {p.get('title', '')}\n"
            f"Tags: {', '.join(p.get('tags', []))}\n"
            f"Question: {q_preview}\nAnswer: {a_preview}"
        )

    prompt = (
        "Classify Stack Overflow Q&A pairs for a DevOps incident RAG database.\n"
        "KEEP: real infrastructure/operations problems — pods crashing, services down,\n"
        "databases unreachable, pipelines failing, config errors, deployment failures.\n"
        "REJECT: pure programming questions (syntax, algorithms, library usage),\n"
        "general how-to questions with no operational problem, UI/frontend issues.\n\n"
        f"Classify {len(pairs)} pairs. Return ONLY a JSON array:\n\n"
        + "\n---\n".join(blocks)
        + '\n\n[{"id":12345,"keep":true,"category":"kubernetes|database|application|cicd|infrastructure","confidence":0.9},...]'
    )

    raw = llm.call(prompt, mode="classification")
    result = llm.parse_json(raw)
    return result if isinstance(result, list) else []


def classify_tag(tag: str) -> None:
    q_dir = cfg.raw_dir / tag / "questions"
    if not q_dir.exists():
        log.info(f"[{tag}] no enriched pairs found, skipping")
        return

    pair_files = sorted(q_dir.glob("pair_*.json"))
    log.info(f"[{tag}] classifying {len(pair_files):,} pairs...")

    out_dir = cfg.staging_dir / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    (cfg.staging_dir / "rejected").mkdir(parents=True, exist_ok=True)

    kept = []
    rejected = []
    llm_queue = []

    # Layer 1 — rules
    for f in pair_files:
        try:
            pair = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            log.warning(f"Skipping malformed file {f.name}: {e}")
            continue

        ok, reason = rule_filter(pair)
        if not ok:
            rejected.append({"id": pair.get("question_id"), "layer": "rules", "reason": reason})
        else:
            llm_queue.append(pair)

    log.info(f"  rules: {len(llm_queue):,} pass, {len(rejected):,} rejected")

    # Layer 2 — LLM batches
    total_batches = (len(llm_queue) + cfg.batch_size - 1) // cfg.batch_size
    for bi in range(0, len(llm_queue), cfg.batch_size):
        batch = llm_queue[bi:bi + cfg.batch_size]
        batch_num = bi // cfg.batch_size + 1
        log.info(f"  batch {batch_num}/{total_batches} ({len(batch)})...")

        try:
            results = llm_classify(batch)
        except Exception as e:
            log.error(f"LLM error on batch {batch_num}: {e} — keeping batch as fallback")
            for p in batch:
                p["llm_skipped"] = True
                kept.append(p)
            continue

        rmap = {r.get("id"): r for r in results if isinstance(r, dict)}
        lk = lr = 0

        for p in batch:
            qid = p["question_id"]
            res = rmap.get(qid)
            conf = (res or {}).get("confidence", 0)

            if res and res.get("keep") and conf >= cfg.llm_min_confidence:
                p["llm_category"] = res.get("category", p.get("category", "unknown"))
                p["llm_confidence"] = conf
                kept.append(p)
                lk += 1
            else:
                rejected.append({
                    "id": qid,
                    "layer": "llm",
                    "reason": (res or {}).get("reject_reason", "llm_reject"),
                    "confidence": conf,
                })
                lr += 1

        log.info(f"  batch {batch_num} result: kept={lk} rejected={lr}")

    # save candidates (without full bodies — they're in raw/)
    with open(out_dir / "candidates.jsonl", "w") as f:
        for p in kept:
            slim = {k: v for k, v in p.items() if k not in ("question_body", "answer_body")}
            f.write(json.dumps(slim) + "\n")

    with open(cfg.staging_dir / "rejected" / f"{tag}.jsonl", "w") as f:
        for e in rejected:
            f.write(json.dumps(e) + "\n")

    log.info(f"[{tag}] DONE — kept={len(kept):,} rejected={len(rejected):,}")


def main():
    parser = argparse.ArgumentParser(description="Classify Q&A pairs via rules + LLM")
    parser.add_argument("--tag", help="single tag (default: all)")
    args = parser.parse_args()

    log.info(f"SO Phase 3 — Classification  [{datetime.now():%Y-%m-%d %H:%M:%S}]")
    log.info(f"LLM: {cfg.llm_provider} / {cfg.classification_model()}")

    tags = [t for t in cfg.tags if t.name == args.tag] if args.tag else cfg.tags

    for tag in tags:
        log.info(f"── {tag.name}")
        classify_tag(tag.name)

    log.info("Done. Next: python so_phase4_extract.py")


if __name__ == "__main__":
    main()
