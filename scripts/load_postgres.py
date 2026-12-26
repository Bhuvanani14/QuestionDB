"""One-command PostgreSQL 18 Loader for QuestionDB.

Reads the validated SQLite database (output/question_bank_100k.db) and bulk-loads all tables
into PostgreSQL 18 using fast psycopg COPY streaming.

Usage:
    set DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/question_db
    .venv\\Scripts\\python.exe scripts\\load_postgres.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.storage.database import POSTGRES_SCHEMA


def ensure_database_exists(db_url: str) -> None:
    parsed = urlparse(db_url)
    target_db = parsed.path.lstrip("/") or "question_db"
    admin_url = db_url.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
            if not cur.fetchone():
                cur.execute(f'CREATE DATABASE "{target_db}"')
                print(f"Created PostgreSQL database: {target_db}")


def load_from_sqlite_to_postgres(sqlite_path: str = "output/question_bank_100k.db") -> None:
    load_dotenv()
    db_url = os.getenv("DATABASE_URL")
    if not db_url or "YOUR_PASSWORD" in db_url:
        raise SystemExit(
            "ERROR: Set DATABASE_URL in .env or environment, e.g.:\n"
            "  $env:DATABASE_URL='postgresql://postgres:YOUR_PASSWORD@localhost:5432/question_db'"
        )

    ensure_database_exists(db_url)
    sq = sqlite3.connect(sqlite_path)
    sq_cur = sq.cursor()

    with psycopg.connect(db_url, autocommit=False) as pg:
        with pg.cursor() as cur:
            cur.execute(POSTGRES_SCHEMA)
            cur.execute(
                "TRUNCATE TABLE question_part_a_scores, questions, crawl_jobs, quality_audit_runs, "
                "target_role_skills, role_skill_levels, core_reasoning_metrics, ug_branches, sources RESTART IDENTITY CASCADE;"
            )

            # 1. Reference tables
            for row in sq_cur.execute("SELECT source_id, name, category, crawler_type, base_url, robots_policy, rate_limit_rps, license, enabled FROM sources"):
                cur.execute(
                    "INSERT INTO sources VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (*row[:-1], bool(row[-1])),
                )
            for row in sq_cur.execute("SELECT branch_name, branch_tier FROM ug_branches"):
                cur.execute("INSERT INTO ug_branches (branch_name, branch_tier) VALUES (%s,%s)", row)
            for row in sq_cur.execute("SELECT metric_code, metric_name, description FROM core_reasoning_metrics"):
                cur.execute("INSERT INTO core_reasoning_metrics VALUES (%s,%s,%s)", row)
            for row in sq_cur.execute("SELECT level_id, level_name, meaning, difficulty_band FROM role_skill_levels"):
                cur.execute("INSERT INTO role_skill_levels VALUES (%s,%s,%s,%s)", row)
            for row in sq_cur.execute("SELECT target_role, default_branch, role_skill FROM target_role_skills"):
                cur.execute("INSERT INTO target_role_skills (target_role, default_branch, role_skill) VALUES (%s,%s,%s)", row)
            for row in sq_cur.execute("SELECT job_id, source_id, crawler_type, status, started_at, finished_at, raw_extracted, s3_artifact_key, error_message FROM crawl_jobs"):
                cur.execute("INSERT INTO crawl_jobs VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", row)

            # 2. Bulk COPY questions
            q_cols = (
                "question_uid, canonical_hash, source_id, source_category, source_url, question_type, "
                "question_text, context, options_json, option_count, correct_answer, correct_option_label, "
                "correct_option_index, explanation, ug_branch, ug_branch_tier, subject, topic, audience, "
                "part_a_primary_metric, part_a_secondary_metric, part_a_scores_json, "
                "part_b_target_role, part_b_role_skill, part_b_skill_level, part_b_skill_level_name, "
                "part_b_skill_level_meaning, difficulty_level, difficulty_score, quality_score, "
                "validation_status, enrichment_method, created_at"
            )
            q_count = 0
            with cur.copy(f"COPY questions ({q_cols}) FROM STDIN") as copy:
                for row in sq_cur.execute(f"SELECT {q_cols} FROM questions"):
                    copy.write_row(row)
                    q_count += 1

            # 3. Bulk COPY part_a_scores
            with cur.copy("COPY question_part_a_scores (question_uid, metric_name, score, is_primary) FROM STDIN") as copy_s:
                for row in sq_cur.execute("SELECT question_uid, metric_name, score, is_primary FROM question_part_a_scores"):
                    copy_s.write_row((row[0], row[1], row[2], bool(row[3])))

            for row in sq_cur.execute("SELECT run_id, executed_at, total_raw_extracted, total_approved, total_rejected_quality, total_duplicates_removed, report_json FROM quality_audit_runs"):
                cur.execute("INSERT INTO quality_audit_runs VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)", row)

        pg.commit()
    sq.close()
    print(f"SUCCESS: Loaded {q_count:,d} validated questions into PostgreSQL 18.")


if __name__ == "__main__":
    load_from_sqlite_to_postgres()
