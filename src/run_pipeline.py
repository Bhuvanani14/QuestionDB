"""End-to-End QuestionDB Pipeline Orchestrator.

Implements the complete 5-stage workflow:
  1. Source Discovery (Source Registry + robots.txt compliance)
  2. Web Scraping / Extraction (Scrapy, Playwright, REST APIs, GitHub Quizzes, HF Open Datasets -> S3 archive)
  3. Question Processing (Cleaning -> Two-stage Deduplication -> Hybrid Classification & Metrics -> Optional Gemini LLM)
  4. Validation (Answer verification, option distinctness, taxonomy integrity, quality score >= 0.70)
  5. Storage & Audit (SQLite + FTS5, PostgreSQL 18 load & .sql dump, Parquet export, Quality Audit JSON)
"""

from __future__ import annotations

import argparse
import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from tqdm import tqdm

from src.crawlers import CrawlerManager
from src.models import EnrichedQuestion, RejectedQuestion
from src.pipeline import (
    ContentCleaner,
    DeduplicationService,
    GeminiLLMEnricher,
    HybridQuestionClassifier,
    ValidationService,
)
from src.registry import SourceRegistry
from src.storage import MongoQuestionStore, ObjectStore, QuestionDatabase, QueueStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("questiondb.pipeline")


def run_pipeline(
    force_refresh: bool = False,
    min_quality: float = 0.70,
    exact_cap: int = 0,
) -> Dict[str, Any]:
    load_dotenv()
    run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    executed_at = datetime.now(timezone.utc).isoformat()

    # Stage 1: Source Discovery
    registry = SourceRegistry("config/sources.yaml")
    object_store = ObjectStore("data/s3_store")
    queue_store = QueueStore()
    queue_store.clear_hashes()

    # Stage 2: Web Scraping & Open Dataset Extraction
    crawler_manager = CrawlerManager(registry=registry, object_store=object_store, queue_store=queue_store)
    crawl_jobs = crawler_manager.run_all_jobs(force_refresh=force_refresh)

    # Stage 3 & 4: Processing, Deduplication, Classification, Validation
    cleaner = ContentCleaner()
    deduplicator = DeduplicationService(queue_store=queue_store, jaccard_threshold=0.85, num_perm=64)
    classifier = HybridQuestionClassifier("config/taxonomy.yaml")
    validator = ValidationService("config/taxonomy.yaml", min_quality_score=min_quality)
    llm_enricher = GeminiLLMEnricher()

    approved: List[EnrichedQuestion] = []
    rejected: List[RejectedQuestion] = []
    rejection_reason_counts: Counter[str] = Counter()

    total_raw = 0
    total_cleaned_out = 0
    total_dups = 0
    total_validation_rejected = 0

    # Process higher-priority / richer-explanation sources first so deduplication preserves best version
    priority_order = [
        "indiabix_live",
        "playwright_js_portal",
        "github_linkedin_quizzes",
        "hf_mmlu_pro",
        "hf_sciq",
        "hf_gretel_sql",
        "hf_hendrycks_math",
        "hf_gsm8k",
        "hf_medmcqa_biotech",
        "hf_qasc",
        "hf_scienceqa",
        "hf_python_code",
        "hf_electrical_eng",
        "hf_aptitude_qa",
        "hf_epfl_cs",
        "hf_wmdp",
        "hf_mmlu",
        "hf_ai2_arc",
        "hf_openbookqa",
        "hf_bbh",
        "hf_lsat",
        "hf_race",
        "opentdb_api",
        "trivia_api",
    ]
    available_sources = object_store.list_raw_sources()
    ordered_sources = [s for s in priority_order if s in available_sources] + [
        s for s in available_sources if s not in priority_order
    ]

    logger.info("Processing raw archives from %d sources in priority order...", len(ordered_sources))
    item_seq = 0
    for sid in ordered_sources:
        raw_items = list(object_store.load_raw_questions(sid))
        logger.info("Processing source '%s' (%d raw records)...", sid, len(raw_items))
        for raw in tqdm(raw_items, desc=f"Process {sid}", unit="q", leave=False):
            total_raw += 1
            item_seq += 1

            # 3A. Clean
            cleaned, clean_errs = cleaner.clean(raw)
            if cleaned is None:
                total_cleaned_out += 1
                for r in clean_errs:
                    rejection_reason_counts[f"clean:{r}"] += 1
                rejected.append(
                    RejectedQuestion(
                        source_id=raw.source_id,
                        source_url=raw.source_url,
                        question_preview=raw.question_text[:200],
                        rejection_stage="cleaning",
                        rejection_reasons=clean_errs,
                    )
                )
                continue

            # 3B. Two-stage Deduplication (Exact SHA-256 + Stem + MinHash LSH)
            uid = f"QDB-{item_seq:07d}"
            is_unique, c_hash, dup_reason = deduplicator.check_and_register(cleaned, uid)
            if not is_unique:
                total_dups += 1
                rejection_reason_counts[f"dedup:{dup_reason}"] += 1
                rejected.append(
                    RejectedQuestion(
                        source_id=cleaned.source_id,
                        source_url=cleaned.source_url,
                        question_preview=cleaned.question_text[:200],
                        rejection_stage="deduplication",
                        rejection_reasons=[dup_reason],
                    )
                )
                continue

            # 3C. Hybrid Classification & Metric Tagging (Part A 8 Metrics, Part B Role Skills 0-4, 31 UG Branches)
            enriched = classifier.classify(cleaned, question_uid=uid, canonical_hash=c_hash)

            # 4. Strict Validation & Quality Assurance
            ok, q_score, val_errs = validator.validate(enriched)
            if not ok:
                total_validation_rejected += 1
                for r in val_errs:
                    rejection_reason_counts[f"validate:{r}"] += 1
                rejected.append(
                    RejectedQuestion(
                        source_id=cleaned.source_id,
                        source_url=cleaned.source_url,
                        question_preview=cleaned.question_text[:200],
                        rejection_stage="validation",
                        rejection_reasons=val_errs,
                    )
                )
                continue

            enriched.quality_score = q_score
            approved.append(enriched)

    # Optional Gemini LLM refinement if GEMINI_API_KEY is configured
    if llm_enricher.is_enabled:
        approved = llm_enricher.enrich_batch(approved, max_enrich=100)

    # Optional exact cap (keeps highest quality items if requested)
    if exact_cap > 0 and len(approved) > exact_cap:
        approved.sort(key=lambda q: (-q.quality_score, q.question_uid))
        approved = approved[:exact_cap]

    # Build comprehensive quality & coverage audit report
    audit_report = _build_audit_report(
        run_id=run_id,
        executed_at=executed_at,
        queue_backend=queue_store.backend_name,
        llm_enabled=llm_enricher.is_enabled,
        total_raw=total_raw,
        total_cleaned_out=total_cleaned_out,
        total_dups=total_dups,
        exact_dups=deduplicator.exact_duplicates_removed,
        near_dups=deduplicator.near_duplicates_removed,
        total_validation_rejected=total_validation_rejected,
        rejection_reason_counts=dict(rejection_reason_counts.most_common(30)),
        approved=approved,
    )

    # Stage 5: Persist to MongoDB (Primary) + Portable NDJSON, Parquet & SQLite Copies
    all_sources = registry.list_all()
    mongo_store = MongoQuestionStore(taxonomy_path="config/taxonomy.yaml")
    mongo_ndjson_path = mongo_store.export_ndjson_gz(approved, "output/question_bank_100k_mongo.jsonl.gz")
    mongo_summary: Dict[str, Any] = {}
    try:
        mongo_summary = mongo_store.load_all(all_sources, crawl_jobs, approved, rejected, audit_report)
    except Exception as exc:
        logger.warning("MongoDB live load failed (%s); portable NDJSON/Parquet/SQLite exports remain available.", exc)
    finally:
        mongo_store.close()

    db = QuestionDatabase("output/question_bank_100k.db", "config/taxonomy.yaml")
    sqlite_path = db.build_sqlite(all_sources, crawl_jobs, approved, rejected, audit_report)
    parquet_path = db.export_parquet(approved, "output/question_bank_100k.parquet")

    audit_report["artifacts"] = {
        "mongodb_primary": mongo_summary or {"loaded": False},
        "mongodb_ndjson_gz": str(mongo_ndjson_path),
        "sqlite_db": str(sqlite_path),
        "parquet_file": str(parquet_path),
        "s3_raw_archive_dir": str(object_store.local_bucket_dir),
    }

    report_path = Path("output/quality_audit_report.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(audit_report, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info("==========================================================")
    logger.info("PIPELINE COMPLETE | Approved Unique Questions: %d", len(approved))
    logger.info("Raw Extracted: %d | Duplicates Removed: %d (Exact=%d, Near-LSH=%d) | Quality Rejected: %d",
                total_raw, total_dups, deduplicator.exact_duplicates_removed, deduplicator.near_duplicates_removed,
                total_cleaned_out + total_validation_rejected)
    logger.info("MongoDB: %s | NDJSON: %s | Parquet: %s | SQLite: %s",
                mongo_summary.get("database", "skipped"), mongo_ndjson_path, parquet_path, sqlite_path)
    logger.info("==========================================================")
    return audit_report


def _build_audit_report(
    run_id: str,
    executed_at: str,
    queue_backend: str,
    llm_enabled: bool,
    total_raw: int,
    total_cleaned_out: int,
    total_dups: int,
    exact_dups: int,
    near_dups: int,
    total_validation_rejected: int,
    rejection_reason_counts: Dict[str, int],
    approved: List[EnrichedQuestion],
) -> Dict[str, Any]:
    part_a_dist = Counter(q.part_a_primary_metric for q in approved)
    ug_branch_dist = Counter(q.ug_branch for q in approved)
    ug_tier_dist = Counter(q.ug_branch_tier for q in approved)
    role_dist = Counter(q.part_b_target_role for q in approved)
    skill_level_dist = Counter(f"{q.part_b_skill_level} - {q.part_b_skill_level_name}" for q in approved)
    da_skills_dist = Counter(q.part_b_role_skill for q in approved if q.part_b_target_role == "Data Analyst")
    diff_dist = Counter(q.difficulty_level for q in approved)
    source_dist = Counter(q.source_id for q in approved)
    qtype_dist = Counter(q.question_type for q in approved)
    audience_dist = Counter(q.audience for q in approved)

    avg_quality = round(sum(q.quality_score for q in approved) / max(1, len(approved)), 4)
    min_quality_actual = round(min((q.quality_score for q in approved), default=0.0), 4)

    return {
        "run_id": run_id,
        "executed_at": executed_at,
        "infrastructure": {
            "queue_dedup_backend": queue_backend,
            "llm_enrichment_active": llm_enabled,
        },
        "pipeline_counts": {
            "total_raw_extracted": total_raw,
            "total_approved": len(approved),
            "total_duplicates_removed": total_dups,
            "exact_duplicates_removed": exact_dups,
            "near_duplicates_lsh_removed": near_dups,
            "total_rejected_cleaning": total_cleaned_out,
            "total_rejected_validation": total_validation_rejected,
            "total_rejected_quality": total_cleaned_out + total_validation_rejected,
        },
        "quality_summary": {
            "average_quality_score": avg_quality,
            "minimum_quality_score": min_quality_actual,
            "unique_canonical_hashes": len({q.canonical_hash for q in approved}),
            "duplicate_rate_in_final_db": 0.0 if len({q.canonical_hash for q in approved}) == len(approved) else -1.0,
            "ug_branches_covered": len(ug_branch_dist),
            "part_a_metrics_covered": len(part_a_dist),
            "part_b_skill_levels_covered": len(skill_level_dist),
            "data_analyst_skills_covered": len(da_skills_dist),
        },
        "distributions": {
            "part_a_core_reasoning": dict(part_a_dist.most_common()),
            "part_b_skill_levels": dict(sorted(skill_level_dist.items())),
            "data_analyst_role_skills": dict(da_skills_dist.most_common()),
            "part_b_target_roles": dict(role_dist.most_common()),
            "ug_branch_tiers": dict(ug_tier_dist.most_common()),
            "ug_branches": dict(ug_branch_dist.most_common()),
            "difficulty_levels": dict(diff_dist.most_common()),
            "question_types": dict(qtype_dist.most_common()),
            "audience": dict(audience_dist.most_common()),
            "sources": dict(source_dist.most_common()),
        },
        "top_rejection_reasons": rejection_reason_counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the end-to-end QuestionDB 100k+ scraping & classification pipeline.")
    parser.add_argument("--force-refresh", action="store_true", help="Ignore S3 raw archive checkpoints and re-scrape/re-download all sources.")
    parser.add_argument("--min-quality", type=float, default=0.70, help="Minimum quality score required for approval (default: 0.70).")
    parser.add_argument("--exact-cap", type=int, default=0, help="Optional cap on final approved records (0 = keep all approved >= 100k).")
    args = parser.parse_args()
    run_pipeline(force_refresh=args.force_refresh, min_quality=args.min_quality, exact_cap=args.exact_cap)


if __name__ == "__main__":
    main()
