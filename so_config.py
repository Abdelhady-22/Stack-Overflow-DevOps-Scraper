"""so_config.py — load so_config.yaml with validation and .env support"""

import os
import yaml
from pathlib import Path
from dataclasses import dataclass
from so_logger import get_logger

log = get_logger("config")

# Load .env if python-dotenv is available
try:
    from dotenv import load_dotenv
    load_dotenv()
    log.debug(".env file loaded")
except ImportError:
    pass


def _load() -> dict:
    p = Path(__file__).parent / "so_config.yaml"
    if not p.exists():
        raise FileNotFoundError(f"Config file not found: {p}")
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class Tag:
    name: str
    category: str


_REQUIRED_SECTIONS = ["api", "tags", "discovery", "classification", "llm", "output"]

_REQUIRED_KEYS = {
    "api": ["base_url", "site", "request_delay", "backoff_on_quota", "retries"],
    "discovery": ["require_accepted_answer", "min_question_score", "from_date", "page_size"],
    "classification": ["min_answer_score", "min_question_body_length", "min_answer_body_length", "batch_size", "llm_min_confidence"],
    "llm": ["provider", "min_extraction_confidence", "max_question_chars", "max_answer_chars"],
    "output": ["raw_dir", "staging_dir", "processed_dir", "progress_file"],
}


def _validate(raw: dict) -> None:
    """Validate config structure and raise clear errors for missing keys."""
    for section in _REQUIRED_SECTIONS:
        if section not in raw:
            raise ValueError(f"Missing required config section: '{section}'")

    for section, keys in _REQUIRED_KEYS.items():
        for key in keys:
            if key not in raw[section]:
                raise ValueError(f"Missing required config key: '{section}.{key}'")

    provider = raw["llm"]["provider"]
    if provider not in ("ollama", "openai", "anthropic"):
        raise ValueError(f"Invalid llm.provider: '{provider}'. Must be ollama, openai, or anthropic.")

    if provider == "ollama":
        for k in ["ollama_base_url", "ollama_classification_model", "ollama_extraction_model"]:
            if k not in raw["llm"]:
                raise ValueError(f"Provider is 'ollama' but '{k}' is missing from llm config.")
    elif provider == "openai":
        for k in ["openai_classification_model", "openai_extraction_model"]:
            if k not in raw["llm"]:
                raise ValueError(f"Provider is 'openai' but '{k}' is missing from llm config.")
    elif provider == "anthropic":
        for k in ["anthropic_classification_model", "anthropic_extraction_model"]:
            if k not in raw["llm"]:
                raise ValueError(f"Provider is 'anthropic' but '{k}' is missing from llm config.")

    if not raw.get("tags"):
        raise ValueError("No tags configured. Add at least one tag to 'tags' section.")

    log.debug("Config validation passed")


class SOConfig:
    def __init__(self, raw: dict):
        _validate(raw)
        self._r = raw
        self.tags = [Tag(**t) for t in raw["tags"]]

    # api
    @property
    def base_url(self) -> str:
        return self._r["api"]["base_url"]

    @property
    def site(self) -> str:
        return self._r["api"]["site"]

    @property
    def key(self) -> str:
        """API key — env var SO_API_KEY takes priority over config."""
        env_key = os.environ.get("SO_API_KEY", "").strip()
        return env_key if env_key else self._r["api"].get("key", "")

    @property
    def request_delay(self) -> float:
        return self._r["api"]["request_delay"]

    @property
    def backoff_on_quota(self) -> int:
        return self._r["api"]["backoff_on_quota"]

    @property
    def retries(self) -> int:
        return self._r["api"]["retries"]

    # discovery
    @property
    def require_accepted_answer(self) -> bool:
        return self._r["discovery"]["require_accepted_answer"]

    @property
    def min_question_score(self) -> int:
        return self._r["discovery"]["min_question_score"]

    @property
    def from_date(self) -> int:
        return self._r["discovery"]["from_date"]

    @property
    def max_per_tag(self) -> int | None:
        return self._r["discovery"].get("max_per_tag")

    @property
    def page_size(self) -> int:
        return self._r["discovery"]["page_size"]

    # classification
    @property
    def min_answer_score(self) -> int:
        return self._r["classification"]["min_answer_score"]

    @property
    def min_question_body_length(self) -> int:
        return self._r["classification"]["min_question_body_length"]

    @property
    def min_answer_body_length(self) -> int:
        return self._r["classification"]["min_answer_body_length"]

    @property
    def batch_size(self) -> int:
        return self._r["classification"]["batch_size"]

    @property
    def llm_min_confidence(self) -> float:
        return self._r["classification"]["llm_min_confidence"]

    # llm
    @property
    def llm_provider(self) -> str:
        return self._r["llm"]["provider"]

    @property
    def min_extraction_confidence(self) -> int:
        return self._r["llm"]["min_extraction_confidence"]

    @property
    def max_question_chars(self) -> int:
        return self._r["llm"]["max_question_chars"]

    @property
    def max_answer_chars(self) -> int:
        return self._r["llm"]["max_answer_chars"]

    @property
    def ollama_base_url(self) -> str:
        return self._r["llm"].get("ollama_base_url", "http://localhost:11434")

    def classification_model(self) -> str:
        p = self.llm_provider
        if p == "ollama":
            return self._r["llm"]["ollama_classification_model"]
        if p == "openai":
            return self._r["llm"]["openai_classification_model"]
        if p == "anthropic":
            return self._r["llm"]["anthropic_classification_model"]
        raise ValueError(f"Unknown provider: {p}")

    def extraction_model(self) -> str:
        p = self.llm_provider
        if p == "ollama":
            return self._r["llm"]["ollama_extraction_model"]
        if p == "openai":
            return self._r["llm"]["openai_extraction_model"]
        if p == "anthropic":
            return self._r["llm"]["anthropic_extraction_model"]
        raise ValueError(f"Unknown provider: {p}")

    # output
    @property
    def raw_dir(self) -> Path:
        return Path(self._r["output"]["raw_dir"])

    @property
    def staging_dir(self) -> Path:
        return Path(self._r["output"]["staging_dir"])

    @property
    def processed_dir(self) -> Path:
        return Path(self._r["output"]["processed_dir"])

    @property
    def progress_file(self) -> str:
        return self._r["output"]["progress_file"]


cfg = SOConfig(_load())
