"""Live Scrapy Spider for permitted open educational portal (IndiaBIX, robots.txt Allow: /)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import List, Set
from urllib.parse import urljoin, urlparse

import scrapy
from scrapy.crawler import CrawlerProcess

from src.models import RawQuestion, SourceConfig
from src.parsers import parse_indiabix_html

logger = logging.getLogger(__name__)


class IndiaBixSpider(scrapy.Spider):
    """Scrapy worker extracting HTML and question content across Engineering & Aptitude sections."""

    name = "indiabix_spider"

    def __init__(
        self,
        start_urls: List[str],
        output_jsonl: str,
        raw_html_dir: str,
        source_id: str = "indiabix_live",
        source_category: str = "Competitive exam portals",
        max_records: int = 2000,
        max_pages_per_topic: int = 10,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.start_urls = start_urls
        self.output_jsonl = Path(output_jsonl)
        self.output_jsonl.parent.mkdir(parents=True, exist_ok=True)
        self.raw_html_dir = Path(raw_html_dir)
        self.raw_html_dir.mkdir(parents=True, exist_ok=True)
        self.source_id = source_id
        self.source_category = source_category
        self.max_records = int(max_records)
        self.max_pages_per_topic = int(max_pages_per_topic)
        self.collected = 0
        self.topic_page_counts: dict[str, int] = {}
        self.visited_urls: Set[str] = set()
        self._fh = self.output_jsonl.open("w", encoding="utf-8")

    def closed(self, reason: str) -> None:
        if not self._fh.closed:
            self._fh.close()

    def parse(self, response: scrapy.http.Response):
        if self.collected >= self.max_records:
            return
        url = response.url
        self.visited_urls.add(url)

        parts = [p for p in urlparse(url).path.strip("/").split("/") if p]
        topic_key = "/".join(parts[:2]) if len(parts) >= 2 else (parts[0] if parts else "general")
        page_num = self.topic_page_counts.get(topic_key, 0) + 1
        self.topic_page_counts[topic_key] = page_num

        # Archive sample raw HTML into local S3-style store for first page of each topic
        if page_num == 1:
            safe_name = topic_key.replace("/", "_") + ".html"
            (self.raw_html_dir / safe_name).write_text(response.text, encoding="utf-8", errors="ignore")

        records, next_links = parse_indiabix_html(
            html=response.text,
            url=url,
            source_id=self.source_id,
            source_category=self.source_category,
        )
        for rec in records:
            if self.collected >= self.max_records:
                break
            self._fh.write(rec.model_dump_json() + "\n")
            self.collected += 1

        if self.collected < self.max_records and page_num < self.max_pages_per_topic:
            for link in next_links:
                full = urljoin(url, link)
                link_parts = [p for p in urlparse(full).path.strip("/").split("/") if p]
                link_topic = "/".join(link_parts[:2]) if len(link_parts) >= 2 else ""
                if link_topic == topic_key and full not in self.visited_urls:
                    self.visited_urls.add(full)
                    yield scrapy.Request(full, callback=self.parse)


def run_scrapy_crawl(source: SourceConfig, raw_html_dir: Path, temp_jsonl: Path) -> List[RawQuestion]:
    """Executes the Scrapy spider in an isolated subprocess to avoid Twisted reactor restart issues."""
    start_urls = [urljoin(source.base_url.rstrip("/") + "/", p.lstrip("/")) for p in source.seed_paths]
    cfg_payload = {
        "start_urls": start_urls,
        "output_jsonl": str(temp_jsonl),
        "raw_html_dir": str(raw_html_dir),
        "source_id": source.source_id,
        "source_category": source.category,
        "max_records": source.max_records,
        "download_delay": max(0.25, 1.0 / max(source.rate_limit_rps, 0.5)),
    }
    cfg_file = temp_jsonl.with_suffix(".cfg.json")
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps(cfg_payload), encoding="utf-8")

    cmd = [sys.executable, "-m", "src.crawlers.scrapy_spiders.indiabix_spider", str(cfg_file)]
    logger.info("Launching Scrapy worker for %s (%d seed paths, target<=%d)...", source.source_id, len(start_urls), source.max_records)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        logger.warning("Scrapy subprocess stderr: %s", proc.stderr[-500:])

    records: List[RawQuestion] = []
    if temp_jsonl.exists():
        with temp_jsonl.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(RawQuestion(**json.loads(line)))
    logger.info("Scrapy worker extracted %d live HTML questions from %s.", len(records), source.source_id)
    return records


if __name__ == "__main__":
    cfg_path = Path(sys.argv[1])
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    process = CrawlerProcess(
        settings={
            "ROBOTSTXT_OBEY": True,
            "CONCURRENT_REQUESTS": 6,
            "DOWNLOAD_DELAY": cfg.get("download_delay", 0.35),
            "AUTOTHROTTLE_ENABLED": True,
            "AUTOTHROTTLE_START_DELAY": 0.3,
            "AUTOTHROTTLE_MAX_DELAY": 3.0,
            "DOWNLOAD_TIMEOUT": 15,
            "RETRY_TIMES": 1,
            "LOG_LEVEL": "WARNING",
            "USER_AGENT": "Mozilla/5.0 (compatible; QuestionDBAcademicBot/1.0; +https://github.com/open-edu)",
        }
    )
    process.crawl(
        IndiaBixSpider,
        start_urls=cfg["start_urls"],
        output_jsonl=cfg["output_jsonl"],
        raw_html_dir=cfg["raw_html_dir"],
        source_id=cfg["source_id"],
        source_category=cfg["source_category"],
        max_records=cfg["max_records"],
        max_pages_per_topic=8,
    )
    process.start()
