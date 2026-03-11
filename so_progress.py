"""so_progress.py — persistent progress keyed by tag name"""

import json
import threading
from pathlib import Path
from so_config import cfg
from so_logger import get_logger

log = get_logger("progress")
_lock = threading.Lock()


def _load() -> dict:
    p = Path(cfg.progress_file)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def _save(d: dict) -> None:
    Path(cfg.progress_file).write_text(json.dumps(d, indent=2), encoding="utf-8")


def _k(tag: str, suffix: str) -> str:
    return f"{tag}__{suffix}"


# ── Discovery (Phase 1) ───────────────────────────────────────────────────────

def discovery_done(tag: str) -> bool:
    with _lock:
        return _load().get(_k(tag, "disc_done"), False)


def last_page(tag: str) -> int:
    with _lock:
        return _load().get(_k(tag, "last_page"), 0)


def save_page(tag: str, page: int, question_ids: list[int]) -> None:
    with _lock:
        d = _load()
        pages = d.setdefault(_k(tag, "pages"), {})
        pages[str(page)] = question_ids
        d[_k(tag, "last_page")] = page
        _save(d)


def mark_discovery_done(tag: str, total: int) -> None:
    with _lock:
        d = _load()
        d[_k(tag, "disc_done")] = True
        d[_k(tag, "disc_total")] = total
        _save(d)
        log.info(f"Discovery done: {tag} — {total} questions")


def discovered_ids(tag: str) -> list[int]:
    with _lock:
        d = _load()
        pages = d.get(_k(tag, "pages"), {})
        return [n for ids in pages.values() for n in ids]


# ── Enrichment (Phase 2) ──────────────────────────────────────────────────────

def enriched_ids(tag: str) -> set[int]:
    with _lock:
        return set(_load().get(_k(tag, "enr_ids"), []))


def mark_enriched(tag: str, ids: list[int]) -> None:
    with _lock:
        d = _load()
        key = _k(tag, "enr_ids")
        existing = set(d.get(key, []))
        d[key] = list(existing | set(ids))
        _save(d)


def enrichment_done(tag: str) -> bool:
    with _lock:
        return _load().get(_k(tag, "enr_done"), False)


def mark_enrichment_done(tag: str) -> None:
    with _lock:
        d = _load()
        d[_k(tag, "enr_done")] = True
        _save(d)
        log.info(f"Enrichment done: {tag}")


# ── Summary ───────────────────────────────────────────────────────────────────

def summary() -> str:
    with _lock:
        d = _load()
    lines = ["=== SO Progress ==="]
    for tag in cfg.tags:
        t = tag.name
        disc = d.get(_k(t, "disc_done"), False)
        total = d.get(_k(t, "disc_total"), 0)
        enr = len(d.get(_k(t, "enr_ids"), []))
        enrd = d.get(_k(t, "enr_done"), False)
        lines.append(
            f"  {t:<20} disc={'✓' if disc else '…'} ({total:,}) | enr={enr:,} {'✓' if enrd else '…'}"
        )
    return "\n".join(lines)
