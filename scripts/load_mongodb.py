"""Direct MongoDB Atlas / Local Loader for QuestionDB.

Streams all 141,552 verified questions, taxonomy, sources, crawl jobs, and quality audit runs
from output/question_bank_100k.db into MongoDB (MONGODB_URI / MONGODB_DB_NAME) with strict
JSON Schema validation, unique/compound/text indexes, and portable NDJSON export.

Usage:
    .venv\\Scripts\\python.exe scripts\\load_mongodb.py
"""

from __future__ import annotations

import gzip
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.storage.mongo_store import MongoQuestionStore


def _row_to_mongo_doc(row: sqlite3.Row) -> Dict[str, Any]:
    options = json.loads(row["options_json"])
    part_a_scores = json.loads(row["part_a_scores_json"])
    doc: Dict[str, Any] = {
        "question_uid": row["question_uid"],
        "canonical_hash": row["canonical_hash"],
        "source_id": row["source_id"],
        "source_category": row["source_category"],
        "source_url": row["source_url"],
        "question_type": row["question_type"],
        "question_text": row["question_text"],
        "options": options,
        "option_count": int(row["option_count"]),
        "correct_answer": row["correct_answer"],
        "explanation": row["explanation"],
        "ug_branch": row["ug_branch"],
        "ug_branch_tier": row["ug_branch_tier"],
        "subject": row["subject"],
        "topic": row["topic"],
        "audience": row["audience"],
        "part_a": {
            "primary_metric": row["part_a_primary_metric"],
            "secondary_metric": row["part_a_secondary_metric"],
            "scores": part_a_scores,
        },
        "part_b": {
            "target_role": row["part_b_target_role"],
            "role_skill": row["part_b_role_skill"],
            "skill_level": int(row["part_b_skill_level"]),
            "skill_level_name": row["part_b_skill_level_name"],
            "skill_level_meaning": row["part_b_skill_level_meaning"],
        },
        "difficulty_level": row["difficulty_level"],
        "difficulty_score": float(row["difficulty_score"]),
        "quality_score": float(row["quality_score"]),
        "validation_status": row["validation_status"],
        "enrichment_method": row["enrichment_method"],
        "created_at": row["created_at"],
    }
    if row["context"]:
        doc["context"] = row["context"]
    if row["correct_option_label"] is not None:
        doc["correct_option_label"] = row["correct_option_label"]
    if row["correct_option_index"] is not None:
        doc["correct_option_index"] = int(row["correct_option_index"])
    return doc


def load_into_mongodb(
    sqlite_path: str = "output/question_bank_100k.db",
    ndjson_path: str = "output/question_bank_100k_mongo.jsonl.gz",
    batch_size: int = 2000,
) -> Dict[str, Any]:
    load_dotenv(".env")
    store = MongoQuestionStore(
        uri=os.getenv("MONGODB_URI"),
        db_name=os.getenv("MONGODB_DB_NAME", "question_db"),
        taxonomy_path="config/taxonomy.yaml",
    )
    db = store.connect()
    print(f"Connected to MongoDB database: {store.db_name}")
    store.setup_collections_and_schema(db, reset=True)

    sq = sqlite3.connect(sqlite_path)
    sq.row_factory = sqlite3.Row

    # 1. Taxonomy collection
    taxonomy_docs = [
        {"key": "part_a_core_reasoning", "items": store.taxonomy["part_a_core_reasoning"]},
        {
            "key": "part_b_role_skill_levels",
            "items": [{"level": int(k), **v} for k, v in store.taxonomy["part_b_role_skill_levels"].items()],
        },
        {"key": "ug_branches", "tiers": store.taxonomy["ug_branches"]},
        {"key": "target_roles", "roles": store.taxonomy["target_roles"]},
    ]
    db["taxonomy"].insert_many(taxonomy_docs)

    # 2. Sources & Crawl Jobs
    sources_docs = [dict(r) for r in sq.execute("SELECT * FROM sources")]
    for s in sources_docs:
        s["enabled"] = bool(s["enabled"])
    if sources_docs:
        db["sources"].insert_many(sources_docs)

    jobs_docs = [dict(r) for r in sq.execute("SELECT * FROM crawl_jobs")]
    if jobs_docs:
        db["crawl_jobs"].insert_many(jobs_docs)

    # 3. Bulk-load all verified questions + write portable NDJSON dump simultaneously
    total_q = sq.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    out_ndjson = Path(ndjson_path)
    out_ndjson.parent.mkdir(parents=True, exist_ok=True)

    inserted = 0
    batch: List[Dict[str, Any]] = []
    with gzip.open(out_ndjson, "wt", encoding="utf-8") as gz:
        cursor = sq.execute("SELECT * FROM questions ORDER BY id ASC")
        for row in tqdm(cursor, total=total_q, desc="Uploading to MongoDB", unit="doc"):
            doc = _row_to_mongo_doc(row)
            gz.write(json.dumps(doc, ensure_ascii=False) + "\n")
            batch.append(doc)
            if len(batch) >= batch_size:
                res = db["questions"].insert_many(batch, ordered=False)
                inserted += len(res.inserted_ids)
                batch.clear()
        if batch:
            res = db["questions"].insert_many(batch, ordered=False)
            inserted += len(res.inserted_ids)
            batch.clear()

    # 4. Sample rejected audit docs (up to 2,000) & quality audit run
    rej_docs = []
    for r in sq.execute("SELECT source_id, source_url, question_preview, rejection_stage, rejection_reasons_json, rejected_at FROM rejected_questions LIMIT 2000"):
        rej_docs.append(
            {
                "source_id": r["source_id"],
                "source_url": r["source_url"],
                "question_preview": r["question_preview"],
                "rejection_stage": r["rejection_stage"],
                "rejection_reasons": json.loads(r["rejection_reasons_json"]),
                "rejected_at": r["rejected_at"],
            }
        )
    if rej_docs:
        db["rejected_questions"].insert_many(rej_docs, ordered=False)

    for r in sq.execute("SELECT report_json FROM quality_audit_runs"):
        db["quality_audit_runs"].insert_one(json.loads(r["report_json"]))

    sq.close()

    # 5. Create production unique, compound, and full-text indexes
    print("Building MongoDB unique, compound, and full-text indexes...")
    indexes = store.create_indexes(db)
    stats = db.command("dbStats")
    summary = {
        "database": store.db_name,
        "questions_inserted": inserted,
        "collections": sorted(db.list_collection_names()),
        "indexes_created": indexes,
        "data_size_mb": round(stats.get("dataSize", 0) / (1024 * 1024), 2),
        "storage_size_mb": round(stats.get("storageSize", 0) / (1024 * 1024), 2),
        "index_size_mb": round(stats.get("indexSize", 0) / (1024 * 1024), 2),
        "ndjson_export": str(out_ndjson),
    }
    store.close()
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    load_into_mongodb()
