# QuestionDB — 100k+ Open-Source Technical & Core Reasoning Question Database

End-to-end webscraping, open-dataset ingestion, hybrid classification, deduplication, and quality-validation workflow producing **141,552+ unique, validated questions** stored in **MongoDB Atlas** and browsable live at **[questiondb-explorer.vercel.app](https://questiondb-explorer.vercel.app)**.

## Assessment Framework

### Part A — Core Reasoning (Shared across School & College Students)
Every question is scored across all **8 Core Reasoning metrics** (stored natively in MongoDB under `part_a.primary_metric`, `part_a.secondary_metric`, and the 8-metric `part_a.scores` object):
1. **Quantitative**
2. **Logical & Analytical**
3. **Verbal**
4. **Data & Information Literacy**
5. **Scientific Reasoning**
6. **Computational Thinking**
7. **Spatial & Visual Reasoning**
8. **Applied Problem Solving**

### Part B — Role Skills (Levels 0–4)
Every question is mapped to a **Target Role**, specific **Role Skill** (including full **Data Analyst** coverage: `SQL`, `Excel/Sheets`, `Statistics`, `Data Visualisation`, `Python`, `Communication Insights`, plus 25 engineering/tech roles), and **Proficiency Level (0–4)**:

| Level | Name | What It Means |
|------:|------|---------------|
| `0` | **Not yet** | No working knowledge |
| `1` | **Foundational** | Knows the concepts |
| `2` | **Working** | Can do it with guidance |
| `3` | **Job-ready** | Can do it alone at entry level |
| `4` | **Advanced** | Beyond what an entry-level job needs |

### UG Engineering Branches (All 31 Branches Covered)
- **Core & Popular (7):** CSE, Mechanical, Civil, Electrical, ECE, IT, Chemical
- **Specialized & Emerging (6):** AI/ML, Data Science / Big Data Analytics, Cybersecurity, Robotics & Automation, Cloud Computing, Software Engineering
- **Additional Engineering (18):** Aeronautical, Aerospace, Agricultural, Biomedical, Biotechnology, Automobile, Environmental, Food Technology, Genetic, Marine & Ocean, Metallurgical, Nuclear Science & Engineering, Oil Technology / Petroleum, Production & Industrial, Pharmaceutical Technology (B-Pharma Tech), Textile Chemistry, Transportation, Geo-Science

---

## Architecture & Workflow

```
URL Queue / Source Registry (config/sources.yaml + robots.txt validator)
        │
        ▼
Crawler Manager (src/crawlers/manager.py)
  ├── Scrapy Workers        (src/crawlers/scrapy_spiders/indiabix_spider.py)
  ├── Playwright Workers    (src/crawlers/playwright_worker.py)
  ├── Firecrawl Adapter     (src/crawlers/firecrawl_adapter.py)
  ├── REST API & GitHub     (src/crawlers/api_fetcher.py)
  └── Open HF Datasets      (src/crawlers/hf_dataset_loader.py)
        │
        ▼
Raw Object Store (S3 / local data/s3_store) + HTML/Markdown/PDF Parsers (src/parsers/)
        │
        ▼
Processing Pipeline (src/pipeline/)
  ├── Content Cleaning      (cleaner.py)
  ├── Two-Stage Dedup       (deduplicator.py — Redis/Canonical SHA-256 + MinHash LSH >= 0.85)
  ├── Hybrid Classifier     (classifier.py — Part A 8 metrics, Part B Roles/Levels 0-4, 31 UG Branches)
  ├── Pluggable Gemini LLM  (llm_enricher.py — activates when GEMINI_API_KEY is set)
  └── Strict Validator      (validator.py — answer/option/schema checks, quality_score >= 0.70)
        │
        ▼
Final Databases & Audit Artifacts
  ├── MongoDB Primary DB (question_db)   (questions, taxonomy, sources, crawl_jobs, rejected_questions, quality_audit_runs)
  ├── output/question_bank_100k_mongo.jsonl.gz (Portable NDJSON dump for mongoimport)
  ├── output/question_bank_100k.parquet  (Columnar Parquet for analytics/ML)
  ├── output/question_bank_100k.db       (Local SQLite + FTS5 offline mirror)
  └── output/quality_audit_report.json   (Full pipeline & coverage audit)
```

---

## Quick Start

### 1. Run / Refresh the Full Pipeline (Writes Directly to MongoDB)
```powershell
.\.venv\Scripts\python.exe -m src.run_pipeline
# Force live re-scraping & re-downloading instead of reusing S3 raw checkpoints:
.\.venv\Scripts\python.exe -m src.run_pipeline --force-refresh
```

### 2. Independently Double-Check Quality, Duplicates & Coverage Against MongoDB
```powershell
.\.venv\Scripts\python.exe scripts\verify_database.py
```

### 3. Browse & Search Questions Live from MongoDB
```powershell
.\.venv\Scripts\python.exe scripts\view_questions.py
# Opens interactive web explorer at http://127.0.0.1:8765
```

### 4. Reload Existing Verified Data into Any MongoDB Atlas / Local Cluster
Configure `MONGODB_URI` and `MONGODB_DB_NAME` in `.env`, then run:
```powershell
.\.venv\Scripts\python.exe scripts\load_mongodb.py
```

### 5. Example MongoDB Queries
```javascript
// Pull Job-ready (Level 3) Data Analyst SQL questions
db.questions.find({
  "part_b.target_role": "Data Analyst",
  "part_b.role_skill": "SQL",
  "part_b.skill_level": 3
}).limit(20)

// Full-text search + Part A Spatial & Visual Reasoning filter
db.questions.find({
  $text: { $search: "triangle angle" },
  "part_a.primary_metric": "Spatial & Visual Reasoning"
}).limit(20)
```

---

## How to Load More Data into the Database

All new questions **must** flow through the cleaning, deduplication, classification, and validation pipeline so that MongoDB's unique index (`ux_canonical_hash`) and strict `$jsonSchema` rules (`quality_score >= 0.70`, `part_b.skill_level` in `0..4`) are always satisfied.

### Option A — Expand Existing Sources (Fastest, Zero Code Changes)
Edit `config/sources.yaml` to:
- Add more section URLs under `indiabix_live.seed_paths` (Scrapy) or `playwright_js_portal.seed_paths` (Playwright)
- Add more quiz folders under `github_linkedin_quizzes.topics` (e.g., `react`, `node-js`, `git`, `c-sharp`, `go`)
- Increase `max_records` on any HuggingFace dataset (for example `hf_gretel_sql`, `hf_race`, `hf_medmcqa_biotech`, or `hf_python_code`)
- Enable `firecrawl_structured_extractor` (`enabled: true`, add `seed_paths`, and set `FIRECRAWL_API_KEY` in `.env`)

Then delete only the updated source's cached archive in `data/s3_store/questiondb-raw-extractions/raw_questions/<source_id>.jsonl.gz` (or pass `--force-refresh`) and re-run the pipeline:
```powershell
.\.venv\Scripts\python.exe -m src.run_pipeline
```
Unchanged sources are automatically resumed from `data/s3_store/`, so only newly added/cleared sources are scraped or downloaded before re-deduplicating, re-classifying, and syncing to MongoDB.

### Option B — Add a New Open HuggingFace Dataset
1. Register the dataset in `config/sources.yaml`:
   ```yaml
   - source_id: hf_my_new_dataset
     name: My Open Engineering Exam Bank
     category: University question papers
     crawler_type: hf_dataset
     base_url: https://huggingface.co/datasets/org/my-dataset
     hf_repo: org/my-dataset
     robots_policy: dataset_api
     license: MIT
     enabled: true
     max_records: 10000
   ```
2. Add a `_load_my_new_dataset(self, source)` method returning `List[RawQuestion]` in `src/crawlers/hf_dataset_loader.py` and register `"hf_my_new_dataset"` in `HFDatasetLoader.load()`.
3. Run the pipeline:
   ```powershell
   .\.venv\Scripts\python.exe -m src.run_pipeline
   ```

### Option C — Ingest University / Exam PDF Question Papers
Use the built-in PDF parser (`src/parsers/content_parser.py`) to archive extracted PDF questions into `data/s3_store/`, then run `src.run_pipeline`:
```python
from src.parsers import parse_pdf_question_paper
from src.storage import ObjectStore

records = parse_pdf_question_paper(
    pdf_path="path/to/gate_mechanical_2025.pdf",
    source_id="university_pdf_mech_2025",
    source_category="University question papers",
    raw_subject="Mechanical Engineering",
)
ObjectStore("data/s3_store").save_raw_questions("university_pdf_mech_2025", records)
```
Then run `.\.venv\Scripts\python.exe -m src.run_pipeline` to deduplicate, classify, validate, and publish into MongoDB.

### Option D — Append Custom Questions Directly into MongoDB (Incremental Insert)
If you want to append a custom batch (from CSV, JSON, or an internal question bank) directly into the live `question_db.questions` collection without rebuilding the full database, run each item through `ContentCleaner`, `HybridQuestionClassifier`, and `ValidationService`:
```python
import uuid
from dotenv import load_dotenv
from pymongo.errors import BulkWriteError

from src.models import RawQuestion
from src.pipeline import ContentCleaner, HybridQuestionClassifier, ValidationService
from src.pipeline.deduplicator import compute_canonical_hash
from src.storage.mongo_store import MongoQuestionStore, enriched_to_mongo_doc

load_dotenv(".env")
cleaner = ContentCleaner()
classifier = HybridQuestionClassifier("config/taxonomy.yaml")
validator = ValidationService("config/taxonomy.yaml", min_quality_score=0.70)

raw_batch = [
    RawQuestion(
        source_id="custom_internal",
        source_category="Open edu. repositories",
        source_url="https://example.org/custom",
        question_type="mcq",
        question_text="Which SQL clause filters grouped aggregate rows?",
        options=["WHERE", "HAVING", "ORDER BY", "DISTINCT"],
        correct_answer="HAVING",
        correct_option_index=1,
        explanation="HAVING filters groups produced by GROUP BY, whereas WHERE filters individual rows before grouping.",
        raw_subject="SQL",
        raw_topic="Aggregation",
        raw_difficulty="medium",
    )
]

docs_to_insert = []
for raw in raw_batch:
    cleaned, errs = cleaner.clean(raw)
    if not cleaned:
        continue
    uid = f"QDB-CUSTOM-{uuid.uuid4().hex[:10].upper()}"
    c_hash = compute_canonical_hash(cleaned)
    enriched = classifier.classify(cleaned, question_uid=uid, canonical_hash=c_hash)
    ok, q_score, val_errs = validator.validate(enriched)
    if ok:
        enriched.quality_score = q_score
        docs_to_insert.append(enriched_to_mongo_doc(enriched))

store = MongoQuestionStore()
db = store.connect()
try:
    if docs_to_insert:
        # ordered=False skips any duplicate canonical_hash automatically via ux_canonical_hash
        res = db["questions"].insert_many(docs_to_insert, ordered=False)
        print(f"Inserted {len(res.inserted_ids)} new unique questions.")
except BulkWriteError as exc:
    print(f"Inserted {exc.details.get('nInserted', 0)} new questions (duplicates automatically skipped).")
finally:
    store.close()
```

### Verify After Loading New Data
Always run the independent 16-point MongoDB auditor after adding data to confirm zero duplicates, strict quality compliance, and full metric coverage:
```powershell
.\.venv\Scripts\python.exe scripts\verify_database.py --backend mongodb
```
> **Note on MongoDB Atlas Storage:** On an Atlas M0 Free Tier (512 MB cap), the current 141,552 questions occupy ~141 MB (90 MB compressed data + 50 MB indexes). Keep total cluster disk usage below your cluster tier limit when adding large datasets.

