"""Firecrawl Adapter: Pluggable website-to-structured-content extractor."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import httpx

from src.models import RawQuestion, SourceConfig

logger = logging.getLogger(__name__)


class FirecrawlAdapter:
    """Calls Firecrawl v1 scrape/extract API when FIRECRAWL_API_KEY is configured."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = api_key or os.getenv("FIRECRAWL_API_KEY")

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def scrape_structured_questions(self, url: str, source: SourceConfig) -> List[RawQuestion]:
        if not self.is_configured:
            logger.info("FIRECRAWL_API_KEY not set; skipping Firecrawl extraction for %s.", url)
            return []

        schema: Dict[str, Any] = {
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question_text": {"type": "string"},
                            "options": {"type": "array", "items": {"type": "string"}},
                            "correct_answer": {"type": "string"},
                            "explanation": {"type": "string"},
                            "subject": {"type": "string"},
                        },
                        "required": ["question_text", "options", "correct_answer"],
                    },
                }
            },
            "required": ["questions"],
        }

        payload = {
            "url": url,
            "formats": ["extract"],
            "extract": {
                "schema": schema,
                "prompt": "Extract all technical multiple-choice questions, options, correct answers, and explanations.",
            },
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        resp = httpx.post(source.base_url, json=payload, headers=headers, timeout=60.0)
        resp.raise_for_status()
        items = resp.json().get("data", {}).get("extract", {}).get("questions", [])

        records: List[RawQuestion] = []
        for idx, item in enumerate(items):
            opts = item.get("options") or []
            ans = str(item.get("correct_answer") or "").strip()
            ans_idx = opts.index(ans) if ans in opts else None
            records.append(
                RawQuestion(
                    source_id=source.source_id,
                    source_category=source.category,
                    source_url=url,
                    external_id=f"firecrawl_{idx}",
                    question_type="mcq",
                    question_text=str(item.get("question_text", "")),
                    options=opts,
                    correct_answer=ans,
                    correct_option_index=ans_idx,
                    explanation=item.get("explanation"),
                    raw_subject=item.get("subject"),
                )
            )
        return records
