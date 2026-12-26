"""Crawler Manager: Starts, monitors, checkpoints, and archives all scraping and ingestion jobs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from src.crawlers.api_fetcher import PublicAPIFetcher
from src.crawlers.firecrawl_adapter import FirecrawlAdapter
from src.crawlers.hf_dataset_loader import HFDatasetLoader
from src.crawlers.playwright_worker import PlaywrightWorker
from src.crawlers.scrapy_spiders.indiabix_spider import run_scrapy_crawl
from src.models import CrawlJobRecord, RawQuestion, SourceConfig
from src.registry import SourceRegistry
from src.storage import ObjectStore, QueueStore

logger = logging.getLogger(__name__)


class CrawlerManager:
    """Orchestrates Scrapy, Playwright, Firecrawl, REST API, GitHub, and HF dataset extraction jobs."""

    def __init__(
        self,
        registry: SourceRegistry,
        object_store: ObjectStore,
        queue_store: QueueStore,
    ) -> None:
        self.registry = registry
        self.object_store = object_store
        self.queue_store = queue_store
        self.api_fetcher = PublicAPIFetcher(object_store)
        self.hf_loader = HFDatasetLoader()
        self.playwright_worker = PlaywrightWorker(registry)
        self.firecrawl_adapter = FirecrawlAdapter()

    def run_all_jobs(self, force_refresh: bool = False, only_sources: Optional[List[str]] = None) -> List[CrawlJobRecord]:
        """Executes all enabled sources in the Source Registry and saves raw outputs to ObjectStore."""
        sources = self.registry.list_enabled()
        if only_sources:
            allow = set(only_sources)
            sources = [s for s in sources if s.source_id in allow]

        jobs: List[CrawlJobRecord] = []
        for source in sources:
            job = self.run_source_job(source, force_refresh=force_refresh)
            jobs.append(job)
        return jobs

    def run_source_job(self, source: SourceConfig, force_refresh: bool = False) -> CrawlJobRecord:
        job_id = f"job_{source.source_id}_{uuid.uuid4().hex[:8]}"
        started_at = datetime.now(timezone.utc).isoformat()
        job = CrawlJobRecord(
            job_id=job_id,
            source_id=source.source_id,
            crawler_type=source.crawler_type,
            status="running",
            started_at=started_at,
        )

        # Resume cleanly from S3-style checkpoint if already extracted
        if not force_refresh and self.object_store.exists_raw_questions(source.source_id):
            cached_count = sum(1 for _ in self.object_store.load_raw_questions(source.source_id))
            if cached_count > 0:
                job.status = "completed"
                job.raw_extracted = cached_count
                job.s3_artifact_key = f"s3://{self.object_store.bucket}/raw_questions/{source.source_id}.jsonl.gz"
                job.finished_at = datetime.now(timezone.utc).isoformat()
                logger.info("Job [%s] resumed from S3 archive (%d raw records).", source.source_id, cached_count)
                return job

        logger.info("Starting crawl job %s [%s | %s]...", job_id, source.source_id, source.crawler_type)
        self.queue_store.enqueue_url(source.base_url)

        try:
            records = self._dispatch(source)
            s3_key, count = self.object_store.save_raw_questions(source.source_id, records)
            job.status = "completed"
            job.raw_extracted = count
            job.s3_artifact_key = s3_key
            job.finished_at = datetime.now(timezone.utc).isoformat()
            logger.info("Completed job %s: %d raw questions archived to %s", job_id, count, s3_key)
        except Exception as exc:
            job.status = "failed"
            job.error_message = str(exc)
            job.finished_at = datetime.now(timezone.utc).isoformat()
            logger.error("Job %s failed: %s", job_id, exc)
        return job

    def _dispatch(self, source: SourceConfig) -> List[RawQuestion]:
        ctype = source.crawler_type
        if ctype == "scrapy":
            raw_html_dir = self.object_store.local_bucket_dir / "raw_html" / source.source_id
            temp_jsonl = Path("data/tmp") / f"{source.source_id}_scrapy.jsonl"
            return run_scrapy_crawl(source, raw_html_dir=raw_html_dir, temp_jsonl=temp_jsonl)
        if ctype == "playwright":
            return self.playwright_worker.crawl(source)
        if ctype in ("api", "github"):
            return self.api_fetcher.fetch(source)
        if ctype == "hf_dataset":
            return self.hf_loader.load(source)
        if ctype == "firecrawl":
            records: List[RawQuestion] = []
            for path in source.seed_paths:
                records.extend(self.firecrawl_adapter.scrape_structured_questions(path, source))
            return records
        return []
