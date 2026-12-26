"""ObjectStore: S3-compatible storage for permitted source documents and raw extraction files.

Automatically persists locally under data/s3_store/<bucket>/<key> and optionally mirrors
to AWS S3 when S3_BUCKET and AWS credentials are configured in the environment.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

from src.models import RawQuestion

logger = logging.getLogger(__name__)


class ObjectStore:
    """Stores permitted raw source documents and raw extraction JSONL.gz artifacts."""

    def __init__(self, root_dir: Path | str = "data/s3_store", bucket: Optional[str] = None) -> None:
        self.root_dir = Path(root_dir)
        self.bucket = bucket or os.getenv("S3_BUCKET") or "questiondb-raw-extractions"
        self.local_bucket_dir = self.root_dir / self.bucket
        self.local_bucket_dir.mkdir(parents=True, exist_ok=True)
        self._s3_client = None
        if os.getenv("S3_BUCKET") and os.getenv("AWS_ACCESS_KEY_ID"):
            try:
                import boto3  # type: ignore

                self._s3_client = boto3.client("s3", region_name=os.getenv("AWS_REGION", "us-east-1"))
                logger.info("Connected to remote S3 bucket: %s", self.bucket)
            except Exception as exc:
                logger.warning("boto3 S3 client unavailable (%s); using local S3 layout at %s.", exc, self.local_bucket_dir)

    def _local_path(self, key: str) -> Path:
        path = self.local_bucket_dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def put_raw_document(self, key: str, content: bytes | str) -> str:
        """Persists a raw HTML/PDF/JSON source document."""
        path = self._local_path(key)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        if self._s3_client:
            self._s3_client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return f"s3://{self.bucket}/{key}"

    def save_raw_questions(self, source_id: str, records: Iterable[RawQuestion]) -> tuple[str, int]:
        """Writes raw extracted questions for a source to compressed JSONL in S3 layout."""
        key = f"raw_questions/{source_id}.jsonl.gz"
        path = self._local_path(key)
        count = 0
        with gzip.open(path, "wt", encoding="utf-8") as gz:
            for rec in records:
                gz.write(rec.model_dump_json() + "\n")
                count += 1
        if self._s3_client:
            self._s3_client.upload_file(str(path), self.bucket, key)
        return f"s3://{self.bucket}/{key}", count

    def exists_raw_questions(self, source_id: str) -> bool:
        path = self._local_path(f"raw_questions/{source_id}.jsonl.gz")
        return path.exists() and path.stat().st_size > 20

    def load_raw_questions(self, source_id: str) -> Iterator[RawQuestion]:
        """Streams RawQuestion records back from stored compressed JSONL."""
        path = self._local_path(f"raw_questions/{source_id}.jsonl.gz")
        if not path.exists():
            return
        with gzip.open(path, "rt", encoding="utf-8") as gz:
            for line in gz:
                line = line.strip()
                if not line:
                    continue
                yield RawQuestion(**json.loads(line))

    def list_raw_sources(self) -> List[str]:
        raw_dir = self.local_bucket_dir / "raw_questions"
        if not raw_dir.exists():
            return []
        return sorted(p.name.replace(".jsonl.gz", "") for p in raw_dir.glob("*.jsonl.gz"))
