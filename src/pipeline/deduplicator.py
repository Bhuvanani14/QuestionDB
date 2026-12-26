"""Deduplication Service: Exact canonical SHA-256 hashing + MinHash LSH near-duplicate elimination."""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Set, Tuple

from datasketch import MinHash, MinHashLSH

from src.models import RawQuestion
from src.storage import QueueStore

NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_for_hash(text: str) -> str:
    return NON_ALNUM_RE.sub(" ", text.lower()).strip()


def compute_canonical_hash(question: RawQuestion) -> str:
    """Computes a canonical SHA-256 fingerprint independent of punctuation, casing, and option order."""
    norm_q = normalize_for_hash(question.question_text)
    norm_ctx = normalize_for_hash(question.context or "")[:200]
    norm_opts = sorted(normalize_for_hash(o) for o in question.options)
    payload = f"{norm_q}||{norm_ctx}||{'|'.join(norm_opts)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _build_shingles(text: str, k: int = 3) -> Set[str]:
    tokens = normalize_for_hash(text).split()
    if len(tokens) < k:
        return set(tokens) if tokens else {""}
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


class DeduplicationService:
    """Two-stage deduplicator combining Redis/exact hash check + MinHash LSH near-duplicate filtering."""

    def __init__(
        self,
        queue_store: QueueStore,
        jaccard_threshold: float = 0.85,
        num_perm: int = 64,
    ) -> None:
        self.queue_store = queue_store
        self.jaccard_threshold = jaccard_threshold
        self.num_perm = num_perm
        self._lsh = MinHashLSH(threshold=jaccard_threshold, num_perm=num_perm)
        self._shingle_store: Dict[str, Set[str]] = {}
        self._exact_stem_seen: Set[str] = set()
        self.exact_duplicates_removed = 0
        self.near_duplicates_removed = 0

    def check_and_register(self, question: RawQuestion, item_key: str) -> Tuple[bool, str, str]:
        """Returns (is_unique, canonical_hash, reason_if_duplicate)."""
        c_hash = compute_canonical_hash(question)

        # Stage 1A: Exact canonical hash (stem + context + sorted options) via Redis / QueueStore
        if not self.queue_store.register_hash(c_hash):
            self.exact_duplicates_removed += 1
            return False, c_hash, "exact_canonical_duplicate"

        # Stage 1B: Exact identical normalized stem (even if options were slightly altered across datasets, e.g. MMLU vs MMLU-Pro)
        norm_stem = normalize_for_hash(question.question_text)
        stem_key = f"{norm_stem}||{normalize_for_hash(question.context or '')[:120]}"
        stem_hash = hashlib.md5(stem_key.encode("utf-8")).hexdigest()
        if stem_hash in self._exact_stem_seen:
            self.exact_duplicates_removed += 1
            return False, c_hash, "exact_stem_duplicate"
        self._exact_stem_seen.add(stem_hash)

        # Stage 2: Near-duplicate MinHash LSH on questions with >= 7 tokens
        tokens = norm_stem.split()
        if len(tokens) >= 7:
            shingles = _build_shingles(norm_stem, k=3)
            mh = MinHash(num_perm=self.num_perm)
            for sh in shingles:
                mh.update(sh.encode("utf-8"))

            candidates = self._lsh.query(mh)
            for cand_key in candidates:
                cand_shingles = self._shingle_store.get(cand_key)
                if not cand_shingles:
                    continue
                inter = len(shingles & cand_shingles)
                union = len(shingles | cand_shingles)
                if union > 0 and (inter / union) >= self.jaccard_threshold:
                    self.near_duplicates_removed += 1
                    return False, c_hash, f"near_duplicate_jaccard_{inter / union:.2f}"

            self._lsh.insert(item_key, mh)
            self._shingle_store[item_key] = shingles

        return True, c_hash, ""
