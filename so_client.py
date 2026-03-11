"""so_client.py — Stack Exchange API client with quota + backoff handling"""

import time
import requests
from so_config import cfg
from so_logger import get_logger

log = get_logger("so_api")


class SOClient:
    """
    Thin wrapper around Stack Exchange API v2.3.
    Handles: request delay, quota tracking, backoff, retries, gzip decode.
    """

    def __init__(self):
        self.session = requests.Session()
        self.quota_remaining = 9999
        self.backoff_until = 0.0

    def _get(self, endpoint: str, params: dict) -> dict:
        url = f"{cfg.base_url}{endpoint}"
        params["site"] = cfg.site
        if cfg.key:
            params["key"] = cfg.key

        # respect any backoff the API asked for
        now = time.time()
        if now < self.backoff_until:
            wait = self.backoff_until - now
            log.warning(f"Backoff: sleeping {wait:.0f}s...")
            time.sleep(wait)

        for attempt in range(cfg.retries):
            time.sleep(cfg.request_delay)
            try:
                r = self.session.get(url, params=params, timeout=30)

                # SO API always returns gzip — requests decodes it automatically
                if r.status_code == 200:
                    data = r.json()

                    # track quota
                    self.quota_remaining = data.get("quota_remaining", self.quota_remaining)

                    # API-level backoff (must respect this or get banned)
                    if "backoff" in data:
                        wait = data["backoff"] + 1
                        log.warning(f"API backoff={wait}s (quota_remaining={self.quota_remaining})")
                        self.backoff_until = time.time() + wait
                        time.sleep(wait)

                    # low quota warning
                    if self.quota_remaining < 10:
                        log.warning(f"Quota critically low: {self.quota_remaining} — sleeping {cfg.backoff_on_quota}s")
                        time.sleep(cfg.backoff_on_quota)

                    return data

                if r.status_code == 400:
                    log.error(f"400 Bad Request: {r.text[:200]}")
                    return {}

                if r.status_code == 502:
                    wait = 30 * (attempt + 1)
                    log.warning(f"502 retry {attempt + 1}/{cfg.retries} in {wait}s...")
                    time.sleep(wait)
                    continue

                log.debug(f"HTTP {r.status_code}: {url}")
                return {}

            except (requests.Timeout, requests.ConnectionError) as e:
                log.warning(f"{type(e).__name__} retry {attempt + 1}/{cfg.retries}")
                time.sleep(10 * (attempt + 1))

        log.error(f"Failed after {cfg.retries} retries: {url}")
        return {}

    def get_questions(self, tag: str, page: int) -> dict:
        """
        Fetch one page of questions for a tag.
        Returns raw API response dict with 'items', 'has_more', 'quota_remaining'.
        """
        params = {
            "tagged": tag,
            "filter": "withbody",
            "order": "desc",
            "sort": "votes",
            "page": page,
            "pagesize": cfg.page_size,
            "fromdate": cfg.from_date,
        }
        if cfg.require_accepted_answer:
            params["answers"] = 1

        return self._get("/questions", params)

    def get_answers(self, answer_ids: list[int]) -> dict:
        """
        Fetch full bodies for a list of answer IDs (max 100 per call).
        """
        ids = ";".join(str(i) for i in answer_ids[:100])
        params = {
            "filter": "withbody",
            "order": "desc",
            "sort": "votes",
        }
        return self._get(f"/answers/{ids}", params)

    def get_single_answer(self, answer_id: int) -> dict | None:
        """Fetch one answer by ID."""
        data = self.get_answers([answer_id])
        items = data.get("items", [])
        return items[0] if items else None
