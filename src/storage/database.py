"""QuestionDatabase: PostgreSQL 18 + SQLite + PostgreSQL Dump + Parquet storage layer."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd
import yaml

from src.models import CrawlJobRecord, EnrichedQuestion, RejectedQuestion, SourceConfig

logger = logging.getLogger(__name__)


SQLITE_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    crawler_type TEXT NOT NULL,
    base_url TEXT NOT NULL,
    robots_policy TEXT NOT NULL,
    rate_limit_rps REAL NOT NULL,
    license TEXT NOT NULL,
    enabled INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_jobs (
    job_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    crawler_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    raw_extracted INTEGER NOT NULL DEFAULT 0,
    s3_artifact_key TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS ug_branches (
    branch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    branch_name TEXT NOT NULL UNIQUE,
    branch_tier TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS core_reasoning_metrics (
    metric_code TEXT PRIMARY KEY,
    metric_name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS role_skill_levels (
    level_id INTEGER PRIMARY KEY CHECK (level_id BETWEEN 0 AND 4),
    level_name TEXT NOT NULL UNIQUE,
    meaning TEXT NOT NULL,
    difficulty_band TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS target_role_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_role TEXT NOT NULL,
    default_branch TEXT NOT NULL,
    role_skill TEXT NOT NULL,
    UNIQUE(target_role, role_skill)
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_uid TEXT NOT NULL UNIQUE,
    canonical_hash TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    source_category TEXT NOT NULL,
    source_url TEXT NOT NULL,
    question_type TEXT NOT NULL,
    question_text TEXT NOT NULL,
    context TEXT,
    options_json TEXT NOT NULL,
    option_count INTEGER NOT NULL,
    correct_answer TEXT NOT NULL,
    correct_option_label TEXT,
    correct_option_index INTEGER,
    explanation TEXT NOT NULL,
    ug_branch TEXT NOT NULL,
    ug_branch_tier TEXT NOT NULL,
    subject TEXT NOT NULL,
    topic TEXT NOT NULL,
    audience TEXT NOT NULL,
    part_a_primary_metric TEXT NOT NULL,
    part_a_secondary_metric TEXT,
    part_a_scores_json TEXT NOT NULL,
    part_b_target_role TEXT NOT NULL,
    part_b_role_skill TEXT NOT NULL,
    part_b_skill_level INTEGER NOT NULL CHECK (part_b_skill_level BETWEEN 0 AND 4),
    part_b_skill_level_name TEXT NOT NULL,
    part_b_skill_level_meaning TEXT NOT NULL,
    difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('Easy', 'Medium', 'Hard', 'Expert')),
    difficulty_score REAL NOT NULL CHECK (difficulty_score BETWEEN 1.0 AND 5.0),
    quality_score REAL NOT NULL CHECK (quality_score >= 0.70 AND quality_score <= 1.0),
    validation_status TEXT NOT NULL CHECK (validation_status = 'approved'),
    enrichment_method TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS question_part_a_scores (
    question_uid TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    score REAL NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (question_uid, metric_name)
);

CREATE TABLE IF NOT EXISTS rejected_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    question_preview TEXT NOT NULL,
    rejection_stage TEXT NOT NULL,
    rejection_reasons_json TEXT NOT NULL,
    rejected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quality_audit_runs (
    run_id TEXT PRIMARY KEY,
    executed_at TEXT NOT NULL,
    total_raw_extracted INTEGER NOT NULL,
    total_approved INTEGER NOT NULL,
    total_rejected_quality INTEGER NOT NULL,
    total_duplicates_removed INTEGER NOT NULL,
    report_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_q_ug_branch ON questions(ug_branch);
CREATE INDEX IF NOT EXISTS idx_q_part_a ON questions(part_a_primary_metric);
CREATE INDEX IF NOT EXISTS idx_q_part_b_role ON questions(part_b_target_role);
CREATE INDEX IF NOT EXISTS idx_q_part_b_skill ON questions(part_b_role_skill);
CREATE INDEX IF NOT EXISTS idx_q_part_b_level ON questions(part_b_skill_level);
CREATE INDEX IF NOT EXISTS idx_q_difficulty ON questions(difficulty_level);
CREATE INDEX IF NOT EXISTS idx_q_subject ON questions(subject);
CREATE INDEX IF NOT EXISTS idx_q_source ON questions(source_id);
CREATE INDEX IF NOT EXISTS idx_q_audience ON questions(audience);
CREATE INDEX IF NOT EXISTS idx_q_quality ON questions(quality_score);
CREATE INDEX IF NOT EXISTS idx_q_scores_metric ON question_part_a_scores(metric_name, score);
"""


POSTGRES_SCHEMA = """
-- QuestionDB PostgreSQL 18 Production Schema
-- Assessment Framework: Part A (Core Reasoning - 8 Metrics) & Part B (Role Skills - Levels 0-4)

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    crawler_type TEXT NOT NULL,
    base_url TEXT NOT NULL,
    robots_policy TEXT NOT NULL,
    rate_limit_rps DOUBLE PRECISION NOT NULL,
    license TEXT NOT NULL,
    enabled BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_jobs (
    job_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(source_id),
    crawler_type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    raw_extracted INTEGER NOT NULL DEFAULT 0,
    s3_artifact_key TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS ug_branches (
    branch_id SERIAL PRIMARY KEY,
    branch_name TEXT NOT NULL UNIQUE,
    branch_tier TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS core_reasoning_metrics (
    metric_code TEXT PRIMARY KEY,
    metric_name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS role_skill_levels (
    level_id SMALLINT PRIMARY KEY CHECK (level_id BETWEEN 0 AND 4),
    level_name TEXT NOT NULL UNIQUE,
    meaning TEXT NOT NULL,
    difficulty_band TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS target_role_skills (
    id SERIAL PRIMARY KEY,
    target_role TEXT NOT NULL,
    default_branch TEXT NOT NULL,
    role_skill TEXT NOT NULL,
    UNIQUE(target_role, role_skill)
);

CREATE TABLE IF NOT EXISTS questions (
    id BIGSERIAL PRIMARY KEY,
    question_uid TEXT NOT NULL UNIQUE,
    canonical_hash TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL REFERENCES sources(source_id),
    source_category TEXT NOT NULL,
    source_url TEXT NOT NULL,
    question_type TEXT NOT NULL,
    question_text TEXT NOT NULL,
    context TEXT,
    options_json JSONB NOT NULL,
    option_count SMALLINT NOT NULL,
    correct_answer TEXT NOT NULL,
    correct_option_label TEXT,
    correct_option_index SMALLINT,
    explanation TEXT NOT NULL,
    ug_branch TEXT NOT NULL,
    ug_branch_tier TEXT NOT NULL,
    subject TEXT NOT NULL,
    topic TEXT NOT NULL,
    audience TEXT NOT NULL,
    part_a_primary_metric TEXT NOT NULL,
    part_a_secondary_metric TEXT,
    part_a_scores_json JSONB NOT NULL,
    part_b_target_role TEXT NOT NULL,
    part_b_role_skill TEXT NOT NULL,
    part_b_skill_level SMALLINT NOT NULL CHECK (part_b_skill_level BETWEEN 0 AND 4),
    part_b_skill_level_name TEXT NOT NULL,
    part_b_skill_level_meaning TEXT NOT NULL,
    difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('Easy', 'Medium', 'Hard', 'Expert')),
    difficulty_score DOUBLE PRECISION NOT NULL CHECK (difficulty_score BETWEEN 1.0 AND 5.0),
    quality_score DOUBLE PRECISION NOT NULL CHECK (quality_score >= 0.70 AND quality_score <= 1.0),
    validation_status TEXT NOT NULL CHECK (validation_status = 'approved'),
    enrichment_method TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS question_part_a_scores (
    question_uid TEXT NOT NULL REFERENCES questions(question_uid) ON DELETE CASCADE,
    metric_name TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (question_uid, metric_name)
);

CREATE TABLE IF NOT EXISTS rejected_questions (
    id BIGSERIAL PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    question_preview TEXT NOT NULL,
    rejection_stage TEXT NOT NULL,
    rejection_reasons_json JSONB NOT NULL,
    rejected_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS quality_audit_runs (
    run_id TEXT PRIMARY KEY,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    total_raw_extracted INTEGER NOT NULL,
    total_approved INTEGER NOT NULL,
    total_rejected_quality INTEGER NOT NULL,
    total_duplicates_removed INTEGER NOT NULL,
    report_json JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pg_q_ug_branch ON questions(ug_branch);
CREATE INDEX IF NOT EXISTS idx_pg_q_part_a ON questions(part_a_primary_metric);
CREATE INDEX IF NOT EXISTS idx_pg_q_part_b_role ON questions(part_b_target_role);
CREATE INDEX IF NOT EXISTS idx_pg_q_part_b_skill ON questions(part_b_role_skill);
CREATE INDEX IF NOT EXISTS idx_pg_q_part_b_level ON questions(part_b_skill_level);
CREATE INDEX IF NOT EXISTS idx_pg_q_difficulty ON questions(difficulty_level);
CREATE INDEX IF NOT EXISTS idx_pg_q_subject ON questions(subject);
CREATE INDEX IF NOT EXISTS idx_pg_q_source ON questions(source_id);
CREATE INDEX IF NOT EXISTS idx_pg_q_fts ON questions USING GIN (to_tsvector('english', question_text || ' ' || subject || ' ' || topic));
"""


def _pg_escape(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val).replace("'", "''").replace("\x00", "")
    return f"'{s}'"


class QuestionDatabase:
    """Builds and exports the production QuestionDB in SQLite, PostgreSQL 18, SQL dump, and Parquet."""

    def __init__(
        self,
        sqlite_path: Path | str = "output/question_bank_100k.db",
        taxonomy_path: Path | str = "config/taxonomy.yaml",
    ) -> None:
        self.sqlite_path = Path(sqlite_path)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with Path(taxonomy_path).open("r", encoding="utf-8") as fh:
            self.taxonomy = yaml.safe_load(fh)

    def build_sqlite(
        self,
        sources: List[SourceConfig],
        crawl_jobs: List[CrawlJobRecord],
        questions: List[EnrichedQuestion],
        rejected: List[RejectedQuestion],
        audit_report: Dict[str, Any],
    ) -> Path:
        """Creates a fresh normalized SQLite database with indexes and FTS5 full-text search."""
        if self.sqlite_path.exists():
            self.sqlite_path.unlink()

        conn = sqlite3.connect(str(self.sqlite_path))
        try:
            conn.executescript(SQLITE_SCHEMA)
            cur = conn.cursor()

            # 1. Reference tables
            cur.executemany(
                """INSERT INTO sources (source_id, name, category, crawler_type, base_url, robots_policy, rate_limit_rps, license, enabled)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (s.source_id, s.name, s.category, s.crawler_type, s.base_url, s.robots_policy, s.rate_limit_rps, s.license, int(s.enabled))
                    for s in sources
                ],
            )
            cur.executemany(
                """INSERT INTO crawl_jobs (job_id, source_id, crawler_type, status, started_at, finished_at, raw_extracted, s3_artifact_key, error_message)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (j.job_id, j.source_id, j.crawler_type, j.status, j.started_at, j.finished_at, j.raw_extracted, j.s3_artifact_key, j.error_message)
                    for j in crawl_jobs
                ],
            )
            for tier, branches in self.taxonomy["ug_branches"].items():
                cur.executemany(
                    "INSERT OR IGNORE INTO ug_branches (branch_name, branch_tier) VALUES (?, ?)",
                    [(b, tier) for b in branches],
                )
            cur.executemany(
                "INSERT INTO core_reasoning_metrics (metric_code, metric_name, description) VALUES (?, ?, ?)",
                [(m["code"], m["name"], m["description"]) for m in self.taxonomy["part_a_core_reasoning"]],
            )
            cur.executemany(
                "INSERT INTO role_skill_levels (level_id, level_name, meaning, difficulty_band) VALUES (?, ?, ?, ?)",
                [
                    (int(lvl), meta["name"], meta["meaning"], meta["difficulty_band"])
                    for lvl, meta in self.taxonomy["part_b_role_skill_levels"].items()
                ],
            )
            for role_name, role_meta in self.taxonomy["target_roles"].items():
                cur.executemany(
                    "INSERT OR IGNORE INTO target_role_skills (target_role, default_branch, role_skill) VALUES (?, ?, ?)",
                    [(role_name, role_meta["default_branch"], sk) for sk in role_meta["skills"]],
                )

            # 2. Questions & Part A 8-metric score matrix
            batch_size = 5000
            for start in range(0, len(questions), batch_size):
                chunk = questions[start : start + batch_size]
                cur.executemany(
                    """INSERT INTO questions (
                        question_uid, canonical_hash, source_id, source_category, source_url, question_type,
                        question_text, context, options_json, option_count, correct_answer, correct_option_label,
                        correct_option_index, explanation, ug_branch, ug_branch_tier, subject, topic, audience,
                        part_a_primary_metric, part_a_secondary_metric, part_a_scores_json,
                        part_b_target_role, part_b_role_skill, part_b_skill_level, part_b_skill_level_name,
                        part_b_skill_level_meaning, difficulty_level, difficulty_score, quality_score,
                        validation_status, enrichment_method, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        (
                            q.question_uid,
                            q.canonical_hash,
                            q.source_id,
                            q.source_category,
                            q.source_url,
                            q.question_type,
                            q.question_text,
                            q.context,
                            json.dumps(q.options, ensure_ascii=False),
                            len(q.options),
                            q.correct_answer,
                            q.correct_option_label,
                            q.correct_option_index,
                            q.explanation,
                            q.ug_branch,
                            q.ug_branch_tier,
                            q.subject,
                            q.topic,
                            q.audience,
                            q.part_a_primary_metric,
                            q.part_a_secondary_metric,
                            json.dumps(q.part_a_scores, ensure_ascii=False),
                            q.part_b_target_role,
                            q.part_b_role_skill,
                            q.part_b_skill_level,
                            q.part_b_skill_level_name,
                            q.part_b_skill_level_meaning,
                            q.difficulty_level,
                            q.difficulty_score,
                            q.quality_score,
                            q.validation_status,
                            q.enrichment_method,
                            q.created_at,
                        )
                        for q in chunk
                    ],
                )

                score_rows = []
                for q in chunk:
                    for metric_name, score in q.part_a_scores.items():
                        score_rows.append((q.question_uid, metric_name, float(score), int(metric_name == q.part_a_primary_metric)))
                cur.executemany(
                    "INSERT INTO question_part_a_scores (question_uid, metric_name, score, is_primary) VALUES (?, ?, ?, ?)",
                    score_rows,
                )

            # 3. Rejected audit sample (store up to 25,000 rejection records for audit traceability)
            cur.executemany(
                """INSERT INTO rejected_questions (source_id, source_url, question_preview, rejection_stage, rejection_reasons_json, rejected_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (r.source_id, r.source_url, r.question_preview[:250], r.rejection_stage, json.dumps(r.rejection_reasons), r.rejected_at)
                    for r in rejected[:25000]
                ],
            )

            # 4. Audit run summary
            cur.execute(
                """INSERT INTO quality_audit_runs (run_id, executed_at, total_raw_extracted, total_approved, total_rejected_quality, total_duplicates_removed, report_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    audit_report["run_id"],
                    audit_report["executed_at"],
                    audit_report["pipeline_counts"]["total_raw_extracted"],
                    audit_report["pipeline_counts"]["total_approved"],
                    audit_report["pipeline_counts"]["total_rejected_quality"],
                    audit_report["pipeline_counts"]["total_duplicates_removed"],
                    json.dumps(audit_report, ensure_ascii=False),
                ),
            )

            # 5. Build FTS5 full-text search index
            cur.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS questions_fts USING fts5(
                    question_uid UNINDEXED,
                    question_text,
                    subject,
                    topic,
                    ug_branch,
                    part_b_role_skill
                );
                INSERT INTO questions_fts (question_uid, question_text, subject, topic, ug_branch, part_b_role_skill)
                SELECT question_uid, question_text, subject, topic, ug_branch, part_b_role_skill FROM questions;
                """
            )
            conn.commit()
            logger.info("Built SQLite database at %s with %d approved questions.", self.sqlite_path, len(questions))
        finally:
            conn.close()
        return self.sqlite_path

    def export_parquet(self, questions: List[EnrichedQuestion], parquet_path: Path | str = "output/question_bank_100k.parquet") -> Path:
        """Exports the validated question bank to compressed Apache Parquet."""
        out_path = Path(parquet_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        for q in questions:
            rows.append(
                {
                    "question_uid": q.question_uid,
                    "canonical_hash": q.canonical_hash,
                    "source_id": q.source_id,
                    "source_category": q.source_category,
                    "source_url": q.source_url,
                    "question_type": q.question_type,
                    "question_text": q.question_text,
                    "context": q.context,
                    "options_json": json.dumps(q.options, ensure_ascii=False),
                    "option_count": len(q.options),
                    "correct_answer": q.correct_answer,
                    "correct_option_label": q.correct_option_label,
                    "correct_option_index": q.correct_option_index,
                    "explanation": q.explanation,
                    "ug_branch": q.ug_branch,
                    "ug_branch_tier": q.ug_branch_tier,
                    "subject": q.subject,
                    "topic": q.topic,
                    "audience": q.audience,
                    "part_a_primary_metric": q.part_a_primary_metric,
                    "part_a_secondary_metric": q.part_a_secondary_metric,
                    "part_a_scores_json": json.dumps(q.part_a_scores, ensure_ascii=False),
                    "part_b_target_role": q.part_b_target_role,
                    "part_b_role_skill": q.part_b_role_skill,
                    "part_b_skill_level": q.part_b_skill_level,
                    "part_b_skill_level_name": q.part_b_skill_level_name,
                    "part_b_skill_level_meaning": q.part_b_skill_level_meaning,
                    "difficulty_level": q.difficulty_level,
                    "difficulty_score": q.difficulty_score,
                    "quality_score": q.quality_score,
                    "validation_status": q.validation_status,
                    "enrichment_method": q.enrichment_method,
                    "created_at": q.created_at,
                }
            )
        df = pd.DataFrame(rows)
        df.to_parquet(out_path, index=False, compression="snappy")
        logger.info("Exported Parquet dataset (%d rows) to %s", len(df), out_path)
        return out_path

    def export_postgres_sql(
        self,
        sources: List[SourceConfig],
        crawl_jobs: List[CrawlJobRecord],
        questions: List[EnrichedQuestion],
        audit_report: Dict[str, Any],
        sql_path: Path | str = "output/question_bank_100k_pg.sql",
    ) -> Path:
        """Generates a self-contained PostgreSQL 18 SQL dump using fast multi-row inserts."""
        out_path = Path(sql_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        with out_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("-- QuestionDB PostgreSQL 18 Portable SQL Dump\n")
            fh.write(f"-- Generated at {datetime.now(timezone.utc).isoformat()}\n")
            fh.write("BEGIN;\n")
            fh.write(POSTGRES_SCHEMA)
            fh.write("\n")

            for s in sources:
                fh.write(
                    "INSERT INTO sources (source_id, name, category, crawler_type, base_url, robots_policy, rate_limit_rps, license, enabled) VALUES "
                    f"({_pg_escape(s.source_id)}, {_pg_escape(s.name)}, {_pg_escape(s.category)}, {_pg_escape(s.crawler_type)}, "
                    f"{_pg_escape(s.base_url)}, {_pg_escape(s.robots_policy)}, {s.rate_limit_rps}, {_pg_escape(s.license)}, {_pg_escape(s.enabled)}) "
                    "ON CONFLICT (source_id) DO NOTHING;\n"
                )
            for tier, branches in self.taxonomy["ug_branches"].items():
                for b in branches:
                    fh.write(
                        f"INSERT INTO ug_branches (branch_name, branch_tier) VALUES ({_pg_escape(b)}, {_pg_escape(tier)}) ON CONFLICT (branch_name) DO NOTHING;\n"
                    )
            for m in self.taxonomy["part_a_core_reasoning"]:
                fh.write(
                    f"INSERT INTO core_reasoning_metrics (metric_code, metric_name, description) VALUES ({_pg_escape(m['code'])}, {_pg_escape(m['name'])}, {_pg_escape(m['description'])}) ON CONFLICT (metric_code) DO NOTHING;\n"
                )
            for lvl, meta in self.taxonomy["part_b_role_skill_levels"].items():
                fh.write(
                    f"INSERT INTO role_skill_levels (level_id, level_name, meaning, difficulty_band) VALUES ({int(lvl)}, {_pg_escape(meta['name'])}, {_pg_escape(meta['meaning'])}, {_pg_escape(meta['difficulty_band'])}) ON CONFLICT (level_id) DO NOTHING;\n"
                )
            for role_name, role_meta in self.taxonomy["target_roles"].items():
                for sk in role_meta["skills"]:
                    fh.write(
                        f"INSERT INTO target_role_skills (target_role, default_branch, role_skill) VALUES ({_pg_escape(role_name)}, {_pg_escape(role_meta['default_branch'])}, {_pg_escape(sk)}) ON CONFLICT (target_role, role_skill) DO NOTHING;\n"
                    )

            for j in crawl_jobs:
                fh.write(
                    "INSERT INTO crawl_jobs (job_id, source_id, crawler_type, status, started_at, finished_at, raw_extracted, s3_artifact_key, error_message) VALUES "
                    f"({_pg_escape(j.job_id)}, {_pg_escape(j.source_id)}, {_pg_escape(j.crawler_type)}, {_pg_escape(j.status)}, "
                    f"{_pg_escape(j.started_at)}, {_pg_escape(j.finished_at)}, {j.raw_extracted}, {_pg_escape(j.s3_artifact_key)}, {_pg_escape(j.error_message)}) "
                    "ON CONFLICT (job_id) DO NOTHING;\n"
                )

            # Batch insert questions (500 rows per INSERT for fast psql loading)
            cols = (
                "question_uid, canonical_hash, source_id, source_category, source_url, question_type, "
                "question_text, context, options_json, option_count, correct_answer, correct_option_label, "
                "correct_option_index, explanation, ug_branch, ug_branch_tier, subject, topic, audience, "
                "part_a_primary_metric, part_a_secondary_metric, part_a_scores_json, "
                "part_b_target_role, part_b_role_skill, part_b_skill_level, part_b_skill_level_name, "
                "part_b_skill_level_meaning, difficulty_level, difficulty_score, quality_score, "
                "validation_status, enrichment_method, created_at"
            )
            batch_size = 250
            for start in range(0, len(questions), batch_size):
                chunk = questions[start : start + batch_size]
                fh.write(f"INSERT INTO questions ({cols}) VALUES\n")
                vals = []
                for q in chunk:
                    row_sql = (
                        f"({_pg_escape(q.question_uid)}, {_pg_escape(q.canonical_hash)}, {_pg_escape(q.source_id)}, "
                        f"{_pg_escape(q.source_category)}, {_pg_escape(q.source_url)}, {_pg_escape(q.question_type)}, "
                        f"{_pg_escape(q.question_text)}, {_pg_escape(q.context)}, {_pg_escape(json.dumps(q.options, ensure_ascii=False))}::jsonb, "
                        f"{len(q.options)}, {_pg_escape(q.correct_answer)}, {_pg_escape(q.correct_option_label)}, "
                        f"{_pg_escape(q.correct_option_index)}, {_pg_escape(q.explanation)}, {_pg_escape(q.ug_branch)}, "
                        f"{_pg_escape(q.ug_branch_tier)}, {_pg_escape(q.subject)}, {_pg_escape(q.topic)}, {_pg_escape(q.audience)}, "
                        f"{_pg_escape(q.part_a_primary_metric)}, {_pg_escape(q.part_a_secondary_metric)}, "
                        f"{_pg_escape(json.dumps(q.part_a_scores, ensure_ascii=False))}::jsonb, "
                        f"{_pg_escape(q.part_b_target_role)}, {_pg_escape(q.part_b_role_skill)}, {q.part_b_skill_level}, "
                        f"{_pg_escape(q.part_b_skill_level_name)}, {_pg_escape(q.part_b_skill_level_meaning)}, "
                        f"{_pg_escape(q.difficulty_level)}, {q.difficulty_score}, {q.quality_score}, "
                        f"{_pg_escape(q.validation_status)}, {_pg_escape(q.enrichment_method)}, {_pg_escape(q.created_at)})"
                    )
                    vals.append(row_sql)
                fh.write(",\n".join(vals) + "\nON CONFLICT (canonical_hash) DO NOTHING;\n")

            fh.write(
                "INSERT INTO quality_audit_runs (run_id, executed_at, total_raw_extracted, total_approved, total_rejected_quality, total_duplicates_removed, report_json) VALUES "
                f"({_pg_escape(audit_report['run_id'])}, {_pg_escape(audit_report['executed_at'])}, "
                f"{audit_report['pipeline_counts']['total_raw_extracted']}, {audit_report['pipeline_counts']['total_approved']}, "
                f"{audit_report['pipeline_counts']['total_rejected_quality']}, {audit_report['pipeline_counts']['total_duplicates_removed']}, "
                f"{_pg_escape(json.dumps(audit_report, ensure_ascii=False))}::jsonb) ON CONFLICT (run_id) DO NOTHING;\n"
            )
            fh.write("COMMIT;\n")

        logger.info("Exported PostgreSQL 18 SQL dump to %s", out_path)
        return out_path

    def load_into_postgres_if_configured(
        self,
        sources: List[SourceConfig],
        crawl_jobs: List[CrawlJobRecord],
        questions: List[EnrichedQuestion],
        audit_report: Dict[str, Any],
    ) -> bool:
        """Directly loads all tables into PostgreSQL 18 using psycopg if DATABASE_URL is configured."""
        db_url = os.getenv("DATABASE_URL")
        if not db_url or "YOUR_PASSWORD" in db_url:
            logger.info("DATABASE_URL not configured with credentials; skipping live PostgreSQL load (SQL dump & loader ready).")
            return False

        try:
            import psycopg

            with psycopg.connect(db_url, autocommit=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(POSTGRES_SCHEMA)
                    for s in sources:
                        cur.execute(
                            """INSERT INTO sources (source_id, name, category, crawler_type, base_url, robots_policy, rate_limit_rps, license, enabled)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (source_id) DO NOTHING""",
                            (s.source_id, s.name, s.category, s.crawler_type, s.base_url, s.robots_policy, s.rate_limit_rps, s.license, s.enabled),
                        )
                    for tier, branches in self.taxonomy["ug_branches"].items():
                        for b in branches:
                            cur.execute(
                                "INSERT INTO ug_branches (branch_name, branch_tier) VALUES (%s, %s) ON CONFLICT (branch_name) DO NOTHING",
                                (b, tier),
                            )
                    for m in self.taxonomy["part_a_core_reasoning"]:
                        cur.execute(
                            "INSERT INTO core_reasoning_metrics (metric_code, metric_name, description) VALUES (%s, %s, %s) ON CONFLICT (metric_code) DO NOTHING",
                            (m["code"], m["name"], m["description"]),
                        )
                    for lvl, meta in self.taxonomy["part_b_role_skill_levels"].items():
                        cur.execute(
                            "INSERT INTO role_skill_levels (level_id, level_name, meaning, difficulty_band) VALUES (%s, %s, %s, %s) ON CONFLICT (level_id) DO NOTHING",
                            (int(lvl), meta["name"], meta["meaning"], meta["difficulty_band"]),
                        )
                    for role_name, role_meta in self.taxonomy["target_roles"].items():
                        for sk in role_meta["skills"]:
                            cur.execute(
                                "INSERT INTO target_role_skills (target_role, default_branch, role_skill) VALUES (%s, %s, %s) ON CONFLICT (target_role, role_skill) DO NOTHING",
                                (role_name, role_meta["default_branch"], sk),
                            )
                    for j in crawl_jobs:
                        cur.execute(
                            """INSERT INTO crawl_jobs (job_id, source_id, crawler_type, status, started_at, finished_at, raw_extracted, s3_artifact_key, error_message)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (job_id) DO NOTHING""",
                            (j.job_id, j.source_id, j.crawler_type, j.status, j.started_at, j.finished_at, j.raw_extracted, j.s3_artifact_key, j.error_message),
                        )

                    # Fast COPY into staging then upsert into questions
                    cur.execute("TRUNCATE TABLE question_part_a_scores, questions RESTART IDENTITY CASCADE;")
                    with cur.copy(
                        """COPY questions (
                            question_uid, canonical_hash, source_id, source_category, source_url, question_type,
                            question_text, context, options_json, option_count, correct_answer, correct_option_label,
                            correct_option_index, explanation, ug_branch, ug_branch_tier, subject, topic, audience,
                            part_a_primary_metric, part_a_secondary_metric, part_a_scores_json,
                            part_b_target_role, part_b_role_skill, part_b_skill_level, part_b_skill_level_name,
                            part_b_skill_level_meaning, difficulty_level, difficulty_score, quality_score,
                            validation_status, enrichment_method, created_at
                        ) FROM STDIN"""
                    ) as copy:
                        for q in questions:
                            copy.write_row(
                                (
                                    q.question_uid,
                                    q.canonical_hash,
                                    q.source_id,
                                    q.source_category,
                                    q.source_url,
                                    q.question_type,
                                    q.question_text,
                                    q.context,
                                    json.dumps(q.options, ensure_ascii=False),
                                    len(q.options),
                                    q.correct_answer,
                                    q.correct_option_label,
                                    q.correct_option_index,
                                    q.explanation,
                                    q.ug_branch,
                                    q.ug_branch_tier,
                                    q.subject,
                                    q.topic,
                                    q.audience,
                                    q.part_a_primary_metric,
                                    q.part_a_secondary_metric,
                                    json.dumps(q.part_a_scores, ensure_ascii=False),
                                    q.part_b_target_role,
                                    q.part_b_role_skill,
                                    q.part_b_skill_level,
                                    q.part_b_skill_level_name,
                                    q.part_b_skill_level_meaning,
                                    q.difficulty_level,
                                    q.difficulty_score,
                                    q.quality_score,
                                    q.validation_status,
                                    q.enrichment_method,
                                    q.created_at,
                                )
                            )

                    with cur.copy("COPY question_part_a_scores (question_uid, metric_name, score, is_primary) FROM STDIN") as copy_scores:
                        for q in questions:
                            for metric_name, score in q.part_a_scores.items():
                                copy_scores.write_row((q.question_uid, metric_name, float(score), metric_name == q.part_a_primary_metric))

                    cur.execute(
                        """INSERT INTO quality_audit_runs (run_id, executed_at, total_raw_extracted, total_approved, total_rejected_quality, total_duplicates_removed, report_json)
                           VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (run_id) DO NOTHING""",
                        (
                            audit_report["run_id"],
                            audit_report["executed_at"],
                            audit_report["pipeline_counts"]["total_raw_extracted"],
                            audit_report["pipeline_counts"]["total_approved"],
                            audit_report["pipeline_counts"]["total_rejected_quality"],
                            audit_report["pipeline_counts"]["total_duplicates_removed"],
                            json.dumps(audit_report, ensure_ascii=False),
                        ),
                    )
                conn.commit()
            logger.info("Successfully loaded %d approved questions directly into PostgreSQL 18.", len(questions))
            return True
        except Exception as exc:
            logger.warning("Direct PostgreSQL load failed (%s); SQLite, Parquet, and PostgreSQL .sql dump remain fully available.", exc)
            return False
