"""Playwright Worker: Handles JavaScript-rendered educational websites with graceful fallback."""

from __future__ import annotations

import logging
from typing import List
from urllib.parse import urljoin

import requests

from src.models import RawQuestion, SourceConfig
from src.parsers import parse_indiabix_html
from src.registry import SourceRegistry

logger = logging.getLogger(__name__)


class PlaywrightWorker:
    """Renders JS-dependent pages via headless Chromium and parses extracted HTML."""

    def __init__(self, registry: SourceRegistry) -> None:
        self.registry = registry

    def crawl(self, source: SourceConfig) -> List[RawQuestion]:
        urls = [urljoin(source.base_url.rstrip("/") + "/", p.lstrip("/")) for p in source.seed_paths]
        urls = [u for u in urls if self.registry.is_url_permitted(source, u)]
        if not urls:
            return []

        records: List[RawQuestion] = []
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
                for url in urls:
                    if len(records) >= source.max_records:
                        break
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=20000)
                        html = page.content()
                        recs, _ = parse_indiabix_html(
                            html=html,
                            url=url,
                            source_id=source.source_id,
                            source_category=source.category,
                        )
                        records.extend(recs)
                    except Exception as exc:
                        logger.warning("Playwright failed on %s: %s", url, exc)
                browser.close()
            logger.info("Playwright worker rendered %d URLs and extracted %d questions.", len(urls), len(records))
            return records[: source.max_records]
        except Exception as exc:
            logger.info(
                "Playwright headless browser not installed (%s); falling back to HTTP+BeautifulSoup for registered seed URLs.",
                str(exc).splitlines()[0],
            )
            for url in urls:
                if len(records) >= source.max_records:
                    break
                try:
                    resp = requests.get(
                        url,
                        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                        timeout=15,
                    )
                    if resp.status_code == 200:
                        recs, _ = parse_indiabix_html(
                            html=resp.text,
                            url=url,
                            source_id=source.source_id,
                            source_category=source.category,
                        )
                        records.extend(recs)
                except Exception as inner_exc:
                    logger.warning("HTTP fallback failed on %s: %s", url, inner_exc)
            return records[: source.max_records]
