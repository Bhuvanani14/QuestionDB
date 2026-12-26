"""Pydantic data models for the QuestionDB ingestion, classification, and validation pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class SourceConfig(BaseModel):
    """Represents a permitted source registered in the Source Registry."""

    source_id: str
    name: str
    category: str
    crawler_type: Literal["scrapy", "playwright", "api", "github", "hf_dataset", "firecrawl", "pdf"]
    base_url: str
    robots_policy: str = "obey"
    rate_limit_rps: float = 2.0
    license: str = "Open Educational"
    enabled: bool = True
    max_records: int = 5000
    hf_repo: Optional[str] = None
    seed_paths: List[str] = Field(default_factory=list)
    topics: List[str] = Field(default_factory=list)
    categories: List[int] = Field(default_factory=list)


class RawQuestion(BaseModel):
    """Raw extracted question prior to cleaning, classification, deduplication, and validation."""

    source_id: str
    source_category: str
    source_url: str
    external_id: Optional[str] = None
    question_type: Literal["mcq", "numerical", "coding", "sql", "short_answer"] = "mcq"
    question_text: str
    context: Optional[str] = None
    options: List[str] = Field(default_factory=list)
    correct_answer: str
    correct_option_index: Optional[int] = None
    explanation: Optional[str] = None
    raw_subject: Optional[str] = None
    raw_topic: Optional[str] = None
    raw_difficulty: Optional[str] = None
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)
    extracted_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class EnrichedQuestion(BaseModel):
    """Validated, deduplicated, and metric-labelled question stored in the final database."""

    question_uid: str
    canonical_hash: str
    source_id: str
    source_category: str
    source_url: str
    question_type: str

    # Content
    question_text: str
    context: Optional[str] = None
    options: List[str] = Field(default_factory=list)
    correct_answer: str
    correct_option_label: Optional[str] = None
    correct_option_index: Optional[int] = None
    explanation: str

    # Academic / Engineering Taxonomy
    ug_branch: str
    ug_branch_tier: str
    subject: str
    topic: str
    audience: Literal["School", "College/UG", "Both"] = "College/UG"

    # Part A: Core Reasoning (8 Metrics)
    part_a_primary_metric: str
    part_a_secondary_metric: Optional[str] = None
    part_a_scores: Dict[str, float] = Field(default_factory=dict)

    # Part B: Role Skills (Target Role, Specific Skill, Levels 0-4)
    part_b_target_role: str
    part_b_role_skill: str
    part_b_skill_level: int = Field(ge=0, le=4)
    part_b_skill_level_name: str
    part_b_skill_level_meaning: str

    # Difficulty & Quality Assurance
    difficulty_level: Literal["Easy", "Medium", "Hard", "Expert"]
    difficulty_score: float = Field(ge=1.0, le=5.0)
    quality_score: float = Field(ge=0.0, le=1.0)
    validation_status: Literal["approved", "rejected"] = "approved"
    enrichment_method: str = "hybrid_taxonomy_nlp"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RejectedQuestion(BaseModel):
    """Audit record for questions rejected during validation or deduplication."""

    source_id: str
    source_url: str
    question_preview: str
    rejection_stage: Literal["cleaning", "deduplication", "validation"]
    rejection_reasons: List[str]
    rejected_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CrawlJobRecord(BaseModel):
    """Tracks execution metrics of each source job managed by Crawler Manager."""

    job_id: str
    source_id: str
    crawler_type: str
    status: Literal["pending", "running", "completed", "failed", "skipped"] = "pending"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    raw_extracted: int = 0
    s3_artifact_key: Optional[str] = None
    error_message: Optional[str] = None
