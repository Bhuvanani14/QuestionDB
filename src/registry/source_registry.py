"""Source Registry: manages permitted websites, APIs, datasets, and robots.txt rules."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import yaml

from src.models import SourceConfig

logger = logging.getLogger(__name__)


class SourceRegistry:
    """Stores websites/datasets and enforces permitted crawling rules."""

    def __init__(self, config_path: Path | str = "config/sources.yaml") -> None:
        self.config_path = Path(config_path)
        self._sources: Dict[str, SourceConfig] = {}
        self._robots_cache: Dict[str, Optional[RobotFileParser]] = {}
        self.load()

    def load(self) -> None:
        if not self.config_path.exists():
            raise FileNotFoundError(f"Source registry config not found: {self.config_path}")
        with self.config_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        self._sources.clear()
        for entry in raw.get("sources", []):
            cfg = SourceConfig(**entry)
            self._sources[cfg.source_id] = cfg
        logger.info("Loaded %d sources from registry (%d enabled).", len(self._sources), len(self.list_enabled()))

    def list_all(self) -> List[SourceConfig]:
        return list(self._sources.values())

    def list_enabled(self) -> List[SourceConfig]:
        return [s for s in self._sources.values() if s.enabled]

    def get(self, source_id: str) -> SourceConfig:
        if source_id not in self._sources:
            raise KeyError(f"Unknown source_id: {source_id}")
        return self._sources[source_id]

    def is_url_permitted(self, source: SourceConfig, url: str, user_agent: str = "QuestionDBBot/1.0") -> bool:
        """Checks robots.txt compliance when robots_policy == 'obey'."""
        if source.robots_policy != "obey":
            return True
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_cache:
            rp = RobotFileParser()
            robots_url = f"{origin}/robots.txt"
            try:
                rp.set_url(robots_url)
                rp.read()
                self._robots_cache[origin] = rp
            except Exception as exc:
                logger.warning("Could not fetch %s (%s); defaulting to cautious allow for registered path.", robots_url, exc)
                self._robots_cache[origin] = None
        rp = self._robots_cache[origin]
        if rp is None:
            return True
        return rp.can_fetch(user_agent, url)
