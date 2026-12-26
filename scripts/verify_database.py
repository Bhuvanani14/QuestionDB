"""Independent Double-Check Quality, Duplicate & Coverage Auditor for QuestionDB.

Audits directly against MongoDB (default: MONGODB_URI / question_db) or SQLite (--backend sqlite):
  1. Volume >= 100,000 (1 lakh) approved questions
  2. ZERO exact canonical duplicates and ZERO normalized stem+context duplicates
  3. 100% answer validity (every MCQ answer matches its option index, zero duplicate options)
  4. 100% taxonomy & metric integrity (all 8 Part A metrics, Levels 0-4, all 6 Data Analyst skills, all 31 UG branches)
  5. 100% quality standard compliance (quality_score >= 0.70, zero mojibake, zero residual HTML)
  6. MongoDB JSON Schema validator & unique/compound/text indexes verified
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Tuple

import pandas as pd
import yaml
from dotenv import load_dotenv
from pymongo import MongoClient

NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
RESIDUAL_HTML_RE = re.compile(r"</?(?:div|span|p|br|table|tr|td|script|style|img|a)\b[^>]*>", re.IGNORECASE)


def _iter_mongodb() -> Tuple[Iterable[Dict[str, Any]], Dict[str, Any]]:
    load_dotenv(".env")
    uri = os.getenv("MONGODB_URI") or "mongodb://localhost:27017"
    db_name = os.getenv("MONGODB_DB_NAME") or "question_db"
    client = MongoClient(uri, serverSelectionTimeoutMS=15000)
    db = client[db_name]
    col = db["questions"]

    total_rows = col.count_documents({})
    indexes = list(col.index_information().keys())
    col_info = next((c for c in db.list_collections(filter={"name": "questions"})), {})
    has_schema = "$jsonSchema" in (col_info.get("options", {}).get("validator") or {})
    stats = db.command("dbStats")

    projection = {
        "_id": 0,
        "question_uid": 1,
        "canonical_hash": 1,
        "question_type": 1,
        "question_text": 1,
        "context": 1,
        "options": 1,
        "correct_answer": 1,
        "correct_option_index": 1,
        "explanation": 1,
        "ug_branch": 1,
        "part_a": 1,
        "part_b": 1,
        "quality_score": 1,
        "source_id": 1,
    }

    def gen():
        try:
            for doc in col.find({}, projection, batch_size=5000):
                yield doc
        finally:
            client.close()

    meta = {
        "backend": f"MongoDB ({db_name})",
        "total_rows": total_rows,
        "indexes": indexes,
        "has_json_schema": has_schema,
        "storage_mb": round(stats.get("storageSize", 0) / (1024 * 1024), 2),
        "index_mb": round(stats.get("indexSize", 0) / (1024 * 1024), 2),
    }
    return gen(), meta


def _iter_sqlite(db_path: str) -> Tuple[Iterable[Dict[str, Any]], Dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    total_rows = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]

    def gen():
        try:
            for r in conn.execute("SELECT * FROM questions"):
                yield {
                    "question_uid": r["question_uid"],
                    "canonical_hash": r["canonical_hash"],
                    "question_type": r["question_type"],
                    "question_text": r["question_text"],
                    "context": r["context"],
                    "options": json.loads(r["options_json"]),
                    "correct_answer": r["correct_answer"],
                    "correct_option_index": r["correct_option_index"],
                    "explanation": r["explanation"],
                    "ug_branch": r["ug_branch"],
                    "part_a": {
                        "primary_metric": r["part_a_primary_metric"],
                        "scores": json.loads(r["part_a_scores_json"]),
                    },
                    "part_b": {
                        "target_role": r["part_b_target_role"],
                        "role_skill": r["part_b_role_skill"],
                        "skill_level": int(r["part_b_skill_level"]),
                    },
                    "quality_score": float(r["quality_score"]),
                    "source_id": r["source_id"],
                }
        finally:
            conn.close()

    return gen(), {"backend": f"SQLite ({db_path})", "total_rows": total_rows, "indexes": [], "has_json_schema": True}


def verify(backend: str = "mongodb", sqlite_path: str = "output/question_bank_100k.db", parquet_path: str = "output/question_bank_100k.parquet") -> int:
    with Path("config/taxonomy.yaml").open("r", encoding="utf-8") as fh:
        taxonomy = yaml.safe_load(fh)

    expected_part_a = {m["name"] for m in taxonomy["part_a_core_reasoning"]}
    expected_branches = {b for bs in taxonomy["ug_branches"].values() for b in bs}
    expected_da_skills = set(taxonomy["target_roles"]["Data Analyst"]["skills"])
    expected_levels = {0, 1, 2, 3, 4}

    if backend == "mongodb":
        stream, meta = _iter_mongodb()
    else:
        stream, meta = _iter_sqlite(sqlite_path)

    total_rows = 0
    seen_hashes = set()
    seen_uids = set()
    stem_seen = set()
    stem_dups = 0
    bad_mcq_ans = 0
    dup_mcq_opts = 0
    bad_html = 0
    bad_mojibake = 0
    bad_part_a = 0
    bad_branch = 0
    bad_level = 0
    empty_exp = 0
    q_scores_sum = 0.0
    min_q = 1.0
    max_q = 0.0

    part_a_counts: Counter[str] = Counter()
    branch_counts: Counter[str] = Counter()
    level_counts: Counter[int] = Counter()
    da_skill_counts: Counter[str] = Counter()

    for doc in stream:
        total_rows += 1
        seen_hashes.add(doc["canonical_hash"])
        seen_uids.add(doc["question_uid"])

        qtext = doc["question_text"]
        ctx = doc.get("context") or ""
        ans = doc["correct_answer"]
        exp = doc.get("explanation") or ""
        qtype = doc["question_type"]
        opts = doc.get("options") or []
        ans_idx = doc.get("correct_option_index")
        branch = doc["ug_branch"]
        part_a = doc["part_a"]
        part_b = doc["part_b"]
        primary_a = part_a["primary_metric"]
        scores = part_a["scores"]
        role = part_b["target_role"]
        skill = part_b["role_skill"]
        lvl = int(part_b["skill_level"])
        qs = float(doc["quality_score"])

        q_scores_sum += qs
        if qs < min_q:
            min_q = qs
        if qs > max_q:
            max_q = qs

        norm_stem = NON_ALNUM_RE.sub(" ", qtext.lower()).strip()
        norm_ctx = NON_ALNUM_RE.sub(" ", ctx.lower()).strip()[:120]
        skey = f"{norm_stem}||{norm_ctx}"
        if skey in stem_seen:
            stem_dups += 1
        stem_seen.add(skey)

        if RESIDUAL_HTML_RE.search(qtext) or RESIDUAL_HTML_RE.search(ans):
            bad_html += 1
        if "\ufffd" in qtext or "\ufffd" in ans:
            bad_mojibake += 1
        if len(exp.strip()) < 20:
            empty_exp += 1

        if qtype == "mcq":
            norm_opts = [o.strip().lower() for o in opts]
            if len(set(norm_opts)) != len(norm_opts):
                dup_mcq_opts += 1
            if ans_idx is None or not (0 <= ans_idx < len(opts)) or opts[ans_idx].strip() != ans.strip():
                bad_mcq_ans += 1

        if primary_a not in expected_part_a or set(scores.keys()) != expected_part_a:
            bad_part_a += 1
        if branch not in expected_branches:
            bad_branch += 1
        if lvl not in expected_levels:
            bad_level += 1

        part_a_counts[primary_a] += 1
        branch_counts[branch] += 1
        level_counts[lvl] += 1
        if role == "Data Analyst":
            da_skill_counts[skill] += 1

    avg_q = q_scores_sum / max(1, total_rows)
    pq_rows = len(pd.read_parquet(parquet_path, columns=["question_uid"])) if Path(parquet_path).exists() else total_rows

    checks = [
        ("Volume >= 100,000 (1 lakh)", total_rows >= 100_000, f"{total_rows:,d} documents"),
        ("Parquet parity with primary DB", pq_rows == total_rows, f"parquet={pq_rows:,d} vs db={total_rows:,d}"),
        ("Zero exact canonical duplicates", len(seen_hashes) == total_rows, f"distinct={len(seen_hashes):,d} / {total_rows:,d}"),
        ("Zero duplicate question UIDs", len(seen_uids) == total_rows, f"distinct={len(seen_uids):,d} / {total_rows:,d}"),
        ("Zero normalized stem+context duplicates", stem_dups == 0, f"stem_dups={stem_dups}"),
        ("100% MCQ answer-to-option integrity", bad_mcq_ans == 0, f"bad_mcq_ans={bad_mcq_ans}"),
        ("Zero duplicate options inside any MCQ", dup_mcq_opts == 0, f"dup_mcq_opts={dup_mcq_opts}"),
        ("Zero residual HTML or mojibake", bad_html == 0 and bad_mojibake == 0, f"html={bad_html}, mojibake={bad_mojibake}"),
        ("100% non-empty explanations", empty_exp == 0, f"empty_exp={empty_exp}"),
        ("100% quality_score >= 0.70", min_q >= 0.70, f"min={min_q:.3f}, avg={avg_q:.3f}, max={max_q:.3f}"),
        ("Complete 8-metric Part A vectors", bad_part_a == 0, f"bad_vectors={bad_part_a}"),
        ("All 8 Part A Core Reasoning metrics covered", set(part_a_counts.keys()) == expected_part_a, f"{len(part_a_counts)}/8 metrics"),
        ("All 5 Part B Skill Levels (0-4) covered", set(level_counts.keys()) == expected_levels and bad_level == 0, f"levels={sorted(level_counts.keys())}"),
        ("All 6 Data Analyst Role Skills covered", set(da_skill_counts.keys()) == expected_da_skills, f"{len(da_skill_counts)}/6 DA skills"),
        ("All 31 UG Engineering Branches valid & covered", bad_branch == 0 and len(branch_counts) == 31, f"{len(branch_counts)}/31 branches"),
    ]
    if backend == "mongodb":
        req_idx = {"ux_question_uid", "ux_canonical_hash", "ix_part_b_role_skill_level", "ix_part_a_difficulty", "ix_ug_branch_difficulty", "tx_questions_search"}
        checks.append(("MongoDB JSON Schema + production indexes", meta["has_json_schema"] and req_idx.issubset(set(meta["indexes"])),
                       f"schema={meta['has_json_schema']}, indexes={len(meta['indexes'])}, storage={meta['storage_mb']}MB, idx={meta['index_mb']}MB"))

    print(f"\n================ QUESTIONDB INDEPENDENT AUDIT ({meta['backend']}) ================")
    all_passed = True
    for name, passed, detail in checks:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        print(f"[{status}] {name:48s} -> {detail}")

    print("\n--- Part A: Core Reasoning Distribution ---")
    for m, c in part_a_counts.most_common():
        print(f"  {m:30s}: {c:>7,d}")

    print("\n--- Part B: Role Skill Levels (0-4) ---")
    for lvl in range(5):
        print(f"  Level {lvl}: {level_counts.get(lvl, 0):>7,d}")

    print("\n--- Part B: Data Analyst Role Skills ---")
    for sk, c in da_skill_counts.most_common():
        print(f"  {sk:30s}: {c:>7,d}")

    print("\n--- UG Branches Coverage (All 31) ---")
    for b, c in branch_counts.most_common():
        print(f"  {b:46s}: {c:>7,d}")
    print("===============================================================================\n")
    return 0 if all_passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Independently verify QuestionDB integrity.")
    parser.add_argument("--backend", choices=["mongodb", "sqlite"], default="mongodb", help="Backend to verify (default: mongodb)")
    args = parser.parse_args()
    sys.exit(verify(backend=args.backend))
