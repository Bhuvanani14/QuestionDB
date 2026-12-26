# QuestionDB — 100k+ Open-Source Technical & Core Reasoning Question Database

End-to-end webscraping, open-dataset ingestion, hybrid classification, deduplication, and quality-validation workflow producing **141,552+ unique, validated questions** ready for assessment applications.

## Assessment Framework

### Part A — Core Reasoning (Shared across School & College Students)
Every question is scored across all **8 Core Reasoning metrics** (stored both as a JSON score vector in `questions.part_a_scores_json` and normalized rows in `question_part_a_scores`):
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
