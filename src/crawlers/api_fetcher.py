"""Public API & GitHub Open Dataset Fetchers (GitHub Skill Quizzes, OpenTDB, The Trivia API)."""

from __future__ import annotations

import html
import logging
import random
import time
from typing import List

import requests

from src.models import RawQuestion, SourceConfig
from src.parsers import parse_github_markdown_quiz
from src.storage import ObjectStore

logger = logging.getLogger(__name__)


class PublicAPIFetcher:
    """Extracts open-licensed questions from GitHub open repos and educational REST APIs."""

    def __init__(self, object_store: ObjectStore) -> None:
        self.object_store = object_store
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "QuestionDBAcademicBot/1.0"})

    def fetch(self, source: SourceConfig) -> List[RawQuestion]:
        if source.crawler_type == "github":
            return self._fetch_github_quizzes(source)
        if source.source_id == "opentdb_api":
            return self._fetch_opentdb(source)
        if source.source_id == "trivia_api":
            return self._fetch_trivia_api(source)
        logger.warning("No API fetcher implemented for %s", source.source_id)
        return []

    def _fetch_github_quizzes(self, source: SourceConfig) -> List[RawQuestion]:
        """Fetches Markdown quiz files from Ebazhanov/linkedin-skill-assessments-quizzes."""
        records: List[RawQuestion] = []
        raw_base = "https://raw.githubusercontent.com/Ebazhanov/linkedin-skill-assessments-quizzes/main"

        for topic in source.topics:
            if len(records) >= source.max_records:
                break
            candidates = [
                f"{raw_base}/{topic}/{topic}-quiz.md",
                f"{raw_base}/{topic}/{topic}-assessment.md",
            ]
            md_text = None
            used_url = ""
            for url in candidates:
                try:
                    resp = self.session.get(url, timeout=15)
                    if resp.status_code == 200 and len(resp.text) > 500:
                        md_text = resp.text
                        used_url = url
                        break
                except Exception:
                    continue

            if not md_text:
                continue

            self.object_store.put_raw_document(f"github_quizzes/{topic}.md", md_text)
            parsed = parse_github_markdown_quiz(
                md_text=md_text,
                url=used_url,
                topic=topic,
                source_id=source.source_id,
                source_category=source.category,
            )
            records.extend(parsed)
            logger.info("GitHub quiz '%s': extracted %d technical questions.", topic, len(parsed))

        return records[: source.max_records]

    def _fetch_opentdb(self, source: SourceConfig) -> List[RawQuestion]:
        """Fetches Science, CS, Math, and Geography MCQs from Open Trivia Database (CC BY-SA 4.0)."""
        records: List[RawQuestion] = []
        rng = random.Random(42)
        for cat_id in source.categories:
            if len(records) >= source.max_records:
                break
            url = f"{source.base_url}?amount=50&category={cat_id}&type=multiple"
            try:
                resp = self.session.get(url, timeout=15)
                data = resp.json()
                for idx, item in enumerate(data.get("results", [])):
                    q_text = html.unescape(item.get("question", "")).strip()
                    correct = html.unescape(item.get("correct_answer", "")).strip()
                    incorrects = [html.unescape(x).strip() for x in item.get("incorrect_answers", [])]
                    options = incorrects + [correct]
                    rng.shuffle(options)
                    ans_idx = options.index(correct)
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=url,
                            external_id=f"opentdb_{cat_id}_{idx}",
                            question_type="mcq",
                            question_text=q_text,
                            options=options,
                            correct_answer=correct,
                            correct_option_index=ans_idx,
                            raw_subject=html.unescape(item.get("category", "Science")),
                            raw_topic=html.unescape(item.get("category", "Science")),
                            raw_difficulty=item.get("difficulty"),
                        )
                    )
                time.sleep(5.1)  # OpenTDB requires 5s between requests per IP
            except Exception as exc:
                logger.warning("OpenTDB category %s failed: %s", cat_id, exc)
        logger.info("OpenTDB API extracted %d STEM questions.", len(records))
        return records[: source.max_records]

    def _fetch_trivia_api(self, source: SourceConfig) -> List[RawQuestion]:
        """Fetches Science & Geography MCQs from The Trivia API."""
        records: List[RawQuestion] = []
        rng = random.Random(101)
        seen_ids = set()
        for batch in range(8):
            if len(records) >= source.max_records:
                break
            url = f"{source.base_url}?categories=science,geography&limit=50"
            try:
                resp = self.session.get(url, timeout=15)
                items = resp.json() if resp.status_code == 200 else []
                for item in items:
                    qid = item.get("id")
                    if not qid or qid in seen_ids:
                        continue
                    seen_ids.add(qid)
                    q_text = (item.get("question") or {}).get("text", "").strip()
                    correct = str(item.get("correctAnswer") or "").strip()
                    incorrects = [str(x).strip() for x in item.get("incorrectAnswers") or []]
                    options = incorrects + [correct]
                    rng.shuffle(options)
                    ans_idx = options.index(correct)
                    tags = item.get("tags") or []
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=url,
                            external_id=f"trivia_{qid}",
                            question_type="mcq",
                            question_text=q_text,
                            options=options,
                            correct_answer=correct,
                            correct_option_index=ans_idx,
                            raw_subject=str(item.get("category", "science")).replace("_", " ").title(),
                            raw_topic=", ".join(tags[:2]) if tags else str(item.get("category", "science")),
                            raw_difficulty=item.get("difficulty"),
                        )
                    )
                time.sleep(0.5)
            except Exception as exc:
                logger.warning("Trivia API batch %d failed: %s", batch, exc)
        logger.info("The Trivia API extracted %d questions.", len(records))
        return records[: source.max_records]
