"""MongoQuestionStore: Primary MongoDB storage layer for QuestionDB.

Supports MongoDB Atlas (mongodb+srv://) and local MongoDB servers with:
- Native nested documents for Part A (8 Core Reasoning metrics) and Part B (Target Role, Role Skill, Levels 0-4)
- MongoDB JSON Schema validation enforcing quality_score >= 0.70 and skill_level in 0..4
- Unique indexes on canonical_hash & question_uid (guaranteed zero duplicates)
- Compound indexes & full-text ($text) search index for fast assessment queries
"""

from __future__ import annotations

import gzip
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml
from pymongo import ASCENDING, DESCENDING, TEXT, MongoClient
from pymongo.database import Database
from pymongo.errors import CollectionInvalid

from src.models import CrawlJobRecord, EnrichedQuestion, RejectedQuestion, SourceConfig

logger = logging.getLogger(__name__)

QUESTIONS_JSON_SCHEMA: Dict[str, Any] = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": [
            "question_uid",
            "canonical_hash",
            "source_id",
            "question_type",
            "question_text",
            "correct_answer",
            "explanation",
            "ug_branch",
            "part_a",
            "part_b",
            "difficulty_level",
            "quality_score",
            "validation_status",
        ],
        "properties": {
            "question_uid": {"bsonType": "string"},
            "canonical_hash": {"bsonType": "string"},
            "question_text": {"bsonType": "string", "minLength": 15},
            "correct_answer": {"bsonType": "string", "minLength": 1},
            "explanation": {"bsonType": "string", "minLength": 20},
            "options": {"bsonType": "array", "items": {"bsonType": "string"}},
            "difficulty_level": {"enum": ["Easy", "Medium", "Hard", "Expert"]},
            "quality_score": {"bsonType": ["double", "int"], "minimum": 0.70, "maximum": 1.0},
            "validation_status": {"enum": ["approved"]},
            "part_a": {
                "bsonType": "object",
                "required": ["primary_metric", "scores"],
                "properties": {
                    "primary_metric": {"bsonType": "string"},
                    "scores": {"bsonType": "object"},
                },
            },
            "part_b": {
                "bsonType": "object",
                "required": ["target_role", "role_skill", "skill_level", "skill_level_name", "skill_level_meaning"],
                "properties": {
                    "target_role": {"bsonType": "string"},
                    "role_skill": {"bsonType": "string"},
                    "skill_level": {"bsonType": "int", "minimum": 0, "maximum": 4},
                    "skill_level_name": {"bsonType": "string"},
                    "skill_level_meaning": {"bsonType": "string"},
                },
            },
        },
    }
}


def enriched_to_mongo_doc(q: EnrichedQuestion) -> Dict[str, Any]:
    """Converts an EnrichedQuestion model into a clean nested MongoDB document."""
    doc: Dict[str, Any] = {
        "question_uid": q.question_uid,
        "canonical_hash": q.canonical_hash,
        "source_id": q.source_id,
        "source_category": q.source_category,
        "source_url": q.source_url,
        "question_type": q.question_type,
        "question_text": q.question_text,
        "options": q.options,
        "option_count": len(q.options),
        "correct_answer": q.correct_answer,
        "explanation": q.explanation,
        "ug_branch": q.ug_branch,
        "ug_branch_tier": q.ug_branch_tier,
        "subject": q.subject,
        "topic": q.topic,
        "audience": q.audience,
        "part_a": {
            "primary_metric": q.part_a_primary_metric,
            "secondary_metric": q.part_a_secondary_metric,
            "scores": q.part_a_scores,
        },
        "part_b": {
            "target_role": q.part_b_target_role,
            "role_skill": q.part_b_role_skill,
            "skill_level": int(q.part_b_skill_level),
            "skill_level_name": q.part_b_skill_level_name,
            "skill_level_meaning": q.part_b_skill_level_meaning,
        },
        "difficulty_level": q.difficulty_level,
        "difficulty_score": float(q.difficulty_score),
        "quality_score": float(q.quality_score),
        "validation_status": q.validation_status,
        "enrichment_method": q.enrichment_method,
        "created_at": q.created_at,
    }
    if q.context:
        doc["context"] = q.context
    if q.correct_option_label is not None:
        doc["correct_option_label"] = q.correct_option_label
    if q.correct_option_index is not None:
        doc["correct_option_index"] = int(q.correct_option_index)
    return doc


class MongoQuestionStore:
    """Manages MongoDB collections, schema validation, indexes, bulk loading, and portable NDJSON export."""

    def __init__(
        self,
        uri: Optional[str] = None,
        db_name: Optional[str] = None,
        taxonomy_path: Path | str = "config/taxonomy.yaml",
    ) -> None:
        self.uri = uri or os.getenv("MONGODB_URI") or "mongodb://localhost:27017"
        self.db_name = db_name or os.getenv("MONGODB_DB_NAME") or "question_db"
        with Path(taxonomy_path).open("r", encoding="utf-8") as fh:
            self.taxonomy = yaml.safe_load(fh)
        self._client: Optional[MongoClient] = None

    def connect(self) -> Database:
        if self._client is None:
            self._client = MongoClient(self.uri, serverSelectionTimeoutMS=15000, retryWrites=True)
            self._client.admin.command("ping")
        return self._client[self.db_name]

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def setup_collections_and_schema(self, db: Database, reset: bool = False) -> None:
        """Creates collections, attaches JSON Schema validation on questions, and builds production indexes."""
        if reset:
            for col in ("questions", "taxonomy", "sources", "crawl_jobs", "rejected_questions", "quality_audit_runs"):
                db[col].drop()

        try:
            db.create_collection(
                "questions",
                validator=QUESTIONS_JSON_SCHEMA,
                validationLevel="strict",
                validationAction="error",
            )
        except CollectionInvalid:
            db.command(
                "collMod",
                "questions",
                validator=QUESTIONS_JSON_SCHEMA,
                validationLevel="strict",
                validationAction="error",
            )

    def create_indexes(self, db: Database) -> List[str]:
        """Creates unique, compound, and full-text indexes on questions and reference collections."""
        q_col = db["questions"]
        created: List[str] = []
        created.append(q_col.create_index([("question_uid", ASCENDING)], unique=True, name="ux_question_uid"))
        created.append(q_col.create_index([("canonical_hash", ASCENDING)], unique=True, name="ux_canonical_hash"))
        created.append(
            q_col.create_index(
                [
                    ("part_b.target_role", ASCENDING),
                    ("part_b.role_skill", ASCENDING),
                    ("part_b.skill_level", ASCENDING),
                ],
                name="ix_part_b_role_skill_level",
            )
        )
        created.append(
            q_col.create_index(
                [("part_a.primary_metric", ASCENDING), ("difficulty_level", ASCENDING)],
                name="ix_part_a_difficulty",
            )
        )
        created.append(
            q_col.create_index(
                [("ug_branch", ASCENDING), ("difficulty_level", ASCENDING)],
                name="ix_ug_branch_difficulty",
            )
        )
        created.append(q_col.create_index([("source_id", ASCENDING)], name="ix_source_id"))
        created.append(q_col.create_index([("quality_score", DESCENDING)], name="ix_quality_score"))
        created.append(
            q_col.create_index(
                [
                    ("question_text", TEXT),
                    ("subject", TEXT),
                    ("topic", TEXT),
                    ("part_b.role_skill", TEXT),
                ],
                name="tx_questions_search",
                default_language="english",
            )
        )

        db["sources"].create_index([("source_id", ASCENDING)], unique=True, name="ux_source_id")
        db["crawl_jobs"].create_index([("job_id", ASCENDING)], unique=True, name="ux_job_id")
        db["taxonomy"].create_index([("key", ASCENDING)], unique=True, name="ux_taxonomy_key")
        db["quality_audit_runs"].create_index([("run_id", ASCENDING)], unique=True, name="ux_run_id")
        return created

    def load_all(
        self,
        sources: List[SourceConfig],
        crawl_jobs: List[CrawlJobRecord],
        questions: List[EnrichedQuestion],
        rejected: List[RejectedQuestion],
        audit_report: Dict[str, Any],
        batch_size: int = 2000,
    ) -> Dict[str, Any]:
        """Full idempotent load of all collections into MongoDB."""
        db = self.connect()
        self.setup_collections_and_schema(db, reset=True)

        # 1. Taxonomy reference docs
        taxonomy_docs = [
            {"key": "part_a_core_reasoning", "items": self.taxonomy["part_a_core_reasoning"]},
            {
                "key": "part_b_role_skill_levels",
                "items": [
                    {"level": int(k), **v} for k, v in self.taxonomy["part_b_role_skill_levels"].items()
                ],
            },
            {
                "key": "ug_branches",
                "tiers": self.taxonomy["ug_branches"],
            },
            {
                "key": "target_roles",
                "roles": self.taxonomy["target_roles"],
            },
        ]
        db["taxonomy"].insert_many(taxonomy_docs)

        # 2. Sources & Crawl Jobs
        if sources:
            db["sources"].insert_many([s.model_dump() for s in sources])
        if crawl_jobs:
            db["crawl_jobs"].insert_many([j.model_dump() for j in crawl_jobs])

        # 3. Bulk insert questions
        inserted = 0
        for start in range(0, len(questions), batch_size):
            batch = [enriched_to_mongo_doc(q) for q in questions[start : start + batch_size]]
            res = db["questions"].insert_many(batch, ordered=False)
            inserted += len(res.inserted_ids)

        # 4. Rejected sample (capped to 2,000 docs to keep cloud storage lean)
        if rejected:
            db["rejected_questions"].insert_many([r.model_dump() for r in rejected[:2000]], ordered=False)

        # 5. Audit Run
        db["quality_audit_runs"].insert_one(dict(audit_report))

        # 6. Build Indexes after bulk insert (faster & smaller index footprint)
        indexes = self.create_indexes(db)
        stats = db.command("dbStats")
        summary = {
            "database": self.db_name,
            "questions_inserted": inserted,
            "indexes_created": indexes,
            "data_size_mb": round(stats.get("dataSize", 0) / (1024 * 1024), 2),
            "storage_size_mb": round(stats.get("storageSize", 0) / (1024 * 1024), 2),
            "index_size_mb": round(stats.get("indexSize", 0) / (1024 * 1024), 2),
        }
        logger.info("Loaded %d questions into MongoDB '%s' (storage=%s MB, index=%s MB).",
                    inserted, self.db_name, summary["storage_size_mb"], summary["index_size_mb"])
        return summary

    def export_ndjson_gz(
        self,
        questions: Iterable[EnrichedQuestion],
        out_path: Path | str = "output/question_bank_100k_mongo.jsonl.gz",
    ) -> Path:
        """Exports all MongoDB question documents to gzipped NDJSON (importable via mongoimport)."""
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as gz:
            for q in questions:
                gz.write(json.dumps(enriched_to_mongo_doc(q), ensure_ascii=False) + "\n")
        return path
