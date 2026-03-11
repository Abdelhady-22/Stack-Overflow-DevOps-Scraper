"""
so_phase4_extract.py — extract structured RAG entries from SO Q&A pairs

Usage:
  python so_phase4_extract.py
  python so_phase4_extract.py --tag kubernetes
"""

import json
import argparse
from pathlib import Path
from datetime import datetime, timezone
from so_config import cfg
from so_schemas import validate_entry
import so_llm as llm
from so_logger import get_logger

log = get_logger("phase4")


EXTRACT_PROMPT = """Extract a structured DevOps incident RAG entry from this Stack Overflow Q&A pair.

Question Title: {title}
Question Tags: {tags}
Question Score: {q_score}  Answer Score: {a_score}

Question Body:
{question}

Accepted Answer:
{answer}

Respond ONLY in JSON, no markdown fences:
{{
  "problem_signature": "short reusable name, e.g. 'Kubernetes Pod OOMKilled on Node Pressure'",
  "problem_description": "2-3 sentences: what breaks, how it manifests, observable symptoms",
  "error_indicators": ["exact error message or log line that identifies this problem"],
  "root_cause": "the underlying reason this happens",
  "proposed_fix": "one sentence: what operational action resolves it",
  "execution_steps": ["exact command or config step 1", "step 2"],
  "fix_type": "restart|scale|rollback|config|custom",
  "environment_clues": ["technologies: kubernetes, docker, postgres, etc"],
  "services_affected": ["service or component names, or empty list"],
  "confidence_in_extraction": 8
}}

Rules:
- execution_steps must be specific runnable commands or precise config changes
- Use placeholders where names are unknown: kubectl rollout restart deployment/<name>
- fix_type: restart=service/pod restart, scale=replica/resource change,
  rollback=version revert, config=setting/env/limit change, custom=other operational fix
- confidence_in_extraction 1-10: 9=perfect commands, 7=good, 5=vague, 3=guessed
- If the answer only suggests checking something without a fix, score confidence <= 4
"""


def trunc(text: str, n: int) -> str:
    """Truncate text to n characters with indicator."""
    text = text or ""
    if len(text) > n:
        return text[:n] + "\n[truncated]"
    return text


def extract_pair(candidate: dict, tag: str) -> dict | None:
    """Extract a structured RAG entry from a Q&A pair."""
    qid = candidate["question_id"]
    pair_path = cfg.raw_dir / tag / "questions" / f"pair_{qid}.json"

    if not pair_path.exists():
        return None

    pair = json.loads(pair_path.read_text())

    prompt = EXTRACT_PROMPT.format(
        title=pair.get("title", ""),
        tags=", ".join(pair.get("tags", [])),
        q_score=pair.get("question_score", 0),
        a_score=pair.get("answer_score", 0),
        question=trunc(pair.get("question_body", ""), cfg.max_question_chars),
        answer=trunc(pair.get("answer_body", ""), cfg.max_answer_chars),
    )

    try:
        raw = llm.call(prompt, mode="extraction")
        ext = llm.parse_json(raw)
    except Exception as e:
        log.error(f"#{qid} LLM error: {e}")
        return None

    if not ext or not isinstance(ext, dict):
        log.warning(f"#{qid} LLM returned non-dict or empty response")
        return None

    conf = ext.get("confidence_in_extraction", 0)
    if conf < cfg.min_extraction_confidence:
        log.debug(f"#{qid} below confidence threshold ({conf})")
        return None

    # confidence score for RAG: map SO signal strength to 1-10 scale
    q_score = pair.get("question_score", 0)
    a_score = pair.get("answer_score", 0)
    rag_confidence = min(10, 1 + (a_score // 10))

    entry = {
        "source": "stackoverflow",
        "source_url": f"https://stackoverflow.com/q/{qid}",
        "source_answer_url": f"https://stackoverflow.com/a/{pair.get('accepted_answer_id')}",
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "question_id": qid,
        "question_score": q_score,
        "answer_score": a_score,
        "view_count": pair.get("view_count", 0),
        "so_tags": pair.get("tags", []),

        # extracted content
        "problem_signature": ext.get("problem_signature", ""),
        "problem_description": ext.get("problem_description", ""),
        "error_indicators": ext.get("error_indicators", []),
        "root_cause": ext.get("root_cause", ""),
        "proposed_fix": ext.get("proposed_fix", ""),
        "execution_steps": ext.get("execution_steps", []),
        "fix_type": ext.get("fix_type", "custom"),
        "environment_clues": ext.get("environment_clues", []),
        "services_affected": ext.get("services_affected", []),

        # RAG metadata
        "category": candidate.get("llm_category", pair.get("category", "unknown")),
        "confidence_in_extraction": conf,
        "confidence_score": rag_confidence,
        "failed_count": 0,
        "suspended": False,
        "deprecated": False,
        "synthetic": False,
        "version": 1,
    }

    # Validate against schema
    is_valid, error = validate_entry(entry)
    if not is_valid:
        log.warning(f"#{qid} schema validation failed: {error}")
        return None

    return entry


def run_tag(tag: str) -> None:
    """Process all candidates for a tag."""
    cp = cfg.staging_dir / tag / "candidates.jsonl"
    if not cp.exists():
        log.info(f"[{tag}] no candidates, skipping")
        return

    out_dir = cfg.processed_dir / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "entries.jsonl"

    # already processed
    done = set()
    if out_path.exists():
        for line in out_path.open():
            try:
                done.add(json.loads(line).get("question_id"))
            except json.JSONDecodeError:
                pass

    candidates = []
    for line in cp.open():
        try:
            c = json.loads(line)
            if c.get("question_id") not in done:
                candidates.append(c)
        except json.JSONDecodeError:
            pass

    log.info(f"[{tag}] {len(candidates):,} to extract ({len(done):,} done)")
    ok = skip = 0

    with open(out_path, "a") as out_f:
        for i, cand in enumerate(candidates, 1):
            qid = cand["question_id"]
            try:
                entry = extract_pair(cand, tag)
            except Exception as e:
                log.error(f"#{qid} extraction error: {e}")
                skip += 1
                continue

            if entry:
                out_f.write(json.dumps(entry) + "\n")
                out_f.flush()
                ok += 1
            else:
                skip += 1

            if i % 50 == 0:
                log.info(f"  [{i}/{len(candidates)}] ok={ok} skip={skip}")

    log.info(f"[{tag}] DONE — extracted={ok:,} skipped={skip:,} → {out_path}")


def main():
    parser = argparse.ArgumentParser(description="Extract structured RAG entries via LLM")
    parser.add_argument("--tag", help="single tag (default: all)")
    args = parser.parse_args()

    log.info(f"SO Phase 4 — Extraction  [{datetime.now():%Y-%m-%d %H:%M:%S}]")
    log.info(f"LLM: {cfg.llm_provider} / {cfg.extraction_model()}")

    tags = [t for t in cfg.tags if t.name == args.tag] if args.tag else cfg.tags

    for tag in tags:
        log.info(f"── {tag.name}")
        run_tag(tag.name)

    log.info("── Final counts:")
    total = 0
    for tag in tags:
        p = cfg.processed_dir / tag.name / "entries.jsonl"
        if p.exists():
            n = sum(1 for _ in p.open())
            total += n
            log.info(f"  {tag.name:<20}: {n:,}")
    log.info(f"  {'TOTAL':<20}: {total:,}")
    log.info("Done. Import so_processed/**/entries.jsonl into Qdrant.")


if __name__ == "__main__":
    main()
