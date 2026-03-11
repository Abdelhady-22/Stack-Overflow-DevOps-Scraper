"""so_schemas.py — Pydantic models for validating SO RAG entry output"""

from typing import Optional
from pydantic import BaseModel, Field, field_validator


class SORAGEntry(BaseModel):
    """Schema for a Stack Overflow RAG entry (Q&A pair → structured incident)."""
    source: str = "stackoverflow"
    source_url: str
    source_answer_url: str
    scraped_at: str
    question_id: int
    question_score: int = 0
    answer_score: int = 0
    view_count: int = 0
    so_tags: list[str] = Field(default_factory=list)

    problem_signature: str = Field(min_length=3)
    problem_description: str = Field(min_length=10)
    error_indicators: list[str] = Field(default_factory=list)
    root_cause: str = ""
    proposed_fix: str = ""
    execution_steps: list[str] = Field(default_factory=list)
    fix_type: str = "custom"
    environment_clues: list[str] = Field(default_factory=list)
    services_affected: list[str] = Field(default_factory=list)

    category: str
    confidence_in_extraction: int = Field(ge=1, le=10)
    confidence_score: int = Field(ge=0, le=10)
    failed_count: int = 0
    suspended: bool = False
    deprecated: bool = False
    synthetic: bool = False
    version: int = 1

    @field_validator("fix_type")
    @classmethod
    def validate_fix_type(cls, v: str) -> str:
        allowed = {"restart", "scale", "rollback", "config", "custom"}
        if v not in allowed:
            return "custom"
        return v


def validate_entry(data: dict) -> tuple[bool, Optional[str]]:
    """Validate a SO RAG entry. Returns (is_valid, error_message)."""
    try:
        SORAGEntry(**data)
        return True, None
    except Exception as e:
        return False, str(e)
