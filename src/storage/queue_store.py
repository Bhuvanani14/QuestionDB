"""QueueStore: Redis-backed URL queue and deduplication hash set with automatic local fallback."""

from __future__ import annotations

import logging
import os
from collections import deque
from typing import Deque, Optional, Set

logger = logging.getLogger(__name__)


class QueueStore:
    """Provides URL queueing and fast deduplication membership checks via Redis or local fallback."""

    def __init__(self, redis_url: Optional[str] = None, namespace: str = "questiondb") -> None:
        self.namespace = namespace
        self.redis_url = redis_url or os.getenv("REDIS_URL")
        self._redis = None
        self._local_queue: Deque[str] = deque()
        self._local_seen_urls: Set[str] = set()
        self._local_seen_hashes: Set[str] = set()

        if self.redis_url:
            try:
                import redis

                client = redis.from_url(self.redis_url, socket_connect_timeout=1.5, decode_responses=True)
                client.ping()
                self._redis = client
                logger.info("Connected to Redis queue & dedup store at %s", self.redis_url)
            except Exception as exc:
                logger.info("Redis not running locally (%s); using high-speed in-process queue/dedup fallback.", exc)

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis is not None else "local_memory"

    def enqueue_url(self, url: str) -> bool:
        """Enqueues a URL if not already visited."""
        if self._redis is not None:
            added = self._redis.sadd(f"{self.namespace}:seen_urls", url)
            if added:
                self._redis.rpush(f"{self.namespace}:url_queue", url)
                return True
            return False
        if url in self._local_seen_urls:
            return False
        self._local_seen_urls.add(url)
        self._local_queue.append(url)
        return True

    def pop_url(self) -> Optional[str]:
        if self._redis is not None:
            return self._redis.lpop(f"{self.namespace}:url_queue")
        return self._local_queue.popleft() if self._local_queue else None

    def register_hash(self, canonical_hash: str) -> bool:
        """Returns True if the hash is new, False if already seen (duplicate)."""
        if self._redis is not None:
            return bool(self._redis.sadd(f"{self.namespace}:seen_hashes", canonical_hash))
        if canonical_hash in self._local_seen_hashes:
            return False
        self._local_seen_hashes.add(canonical_hash)
        return True

    def clear_hashes(self) -> None:
        if self._redis is not None:
            self._redis.delete(f"{self.namespace}:seen_hashes")
        self._local_seen_hashes.clear()
