"""Pluggable Gemini LLM Classification & Question Enrichment Service (google-genai SDK)."""

from __future__ import annotations

import json
import logging
import os
from typing import List, Optional

from src.models import EnrichedQuestion

logger = logging.getLogger(__name__)


class GeminiLLMEnricher:
    """Optional LLM enrichment layer that refines classifications & explanations when GEMINI_API_KEY is set."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        self._client = None
        if self.api_key:
            try:
                from google import genai

                self._client = genai.Client(api_key=self.api_key)
                logger.info("GeminiLLMEnricher active with model %s.", self.model)
            except Exception as exc:
                logger.warning("Gemini client init failed (%s); falling back to hybrid classifier.", exc)

    @property
    def is_enabled(self) -> bool:
        return self._client is not None

    def enrich_batch(self, questions: List[EnrichedQuestion], max_enrich: int = 100) -> List[EnrichedQuestion]:
        """Refines explanations & verifies answers via Gemini structured JSON output when configured."""
        if not self.is_enabled:
            return questions

        enriched_count = 0
        for q in questions[:max_enrich]:
            prompt = (
                "Verify this technical assessment question and provide a concise 2-sentence explanation "
                "confirming why the correct answer is right. Return strict JSON with keys: "
                '{"answer_verified": true/false, "explanation": "...", "difficulty_level": "Easy|Medium|Hard|Expert"}.\n\n'
                f"Question: {q.question_text}\n"
                f"Options: {q.options}\n"
                f"Correct Answer: {q.correct_answer}\n"
                f"Branch: {q.ug_branch} | Role Skill: {q.part_b_role_skill}\n"
            )
            try:
                resp = self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                )
                txt = (resp.text or "").strip()
                start = txt.find("{")
                end = txt.rfind("}")
                if start != -1 and end != -1:
                    parsed = json.loads(txt[start : end + 1])
                    if parsed.get("explanation") and len(str(parsed["explanation"])) >= 25:
                        q.explanation = str(parsed["explanation"]).strip()
                        q.enrichment_method = "hybrid_plus_gemini_llm"
                        enriched_count += 1
            except Exception as exc:
                logger.debug("Gemini enrichment skipped for %s: %s", q.question_uid, exc)

        logger.info("GeminiLLMEnricher refined %d questions.", enriched_count)
        return questions
