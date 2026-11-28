"""Backwards-compatible ScoreStore facade wrapping SQLiteCacheBackend + SQLiteSyntheticStore."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import ScoreResult, SyntheticStats
from .storage.base import CompositeScoreStore, DiffCacheEntry, SyntheticRecord
from .storage.factory import DEFAULT_DB_PATH
from .storage.sqlite import SQLiteCacheBackend, SQLiteSyntheticStore


class ScoreStore(CompositeScoreStore):
    """Legacy-compatible synchronous + async facade over SQLite cache and synthetic store."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        lru_capacity: int = 2048,
    ) -> None:
        raw = db_path if db_path is not None else DEFAULT_DB_PATH
        self.db_path = str(raw)
        self._sqlite_cache = SQLiteCacheBackend(
            db_path=self.db_path, lru_capacity=lru_capacity
        )
        self._sqlite_synthetic = SQLiteSyntheticStore(db_path=self.db_path)
        super().__init__(cache=self._sqlite_cache, synthetic=self._sqlite_synthetic)

    # Legacy synchronous helpers preserved for backwards compatibility
    def get_cached(self, cache_key: str) -> ScoreResult | None:
        return self._sqlite_cache.get_score_sync(cache_key)

    def put_cached(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        self._sqlite_cache.put_score_sync(cache_key, bend_version, result)

    def get_diff_cached(
        self, main_key: str
    ) -> tuple[bool, list[str], list[str], str] | None:
        with self._sqlite_cache._mem._lock:
            entry = self._sqlite_cache._mem._diffs.get(main_key)
            if entry is None:
                return None
            return (entry.passed, entry.native_lines, entry.js_lines, entry.summary)

    def put_diff_cached(
        self,
        main_key: str,
        passed: bool,
        native_lines: list[str],
        js_lines: list[str],
        summary: str,
    ) -> None:
        entry = DiffCacheEntry(
            passed=passed,
            native_lines=native_lines,
            js_lines=js_lines,
            summary=summary,
        )
        with self._sqlite_cache._mem._lock:
            self._sqlite_cache._mem._diffs[main_key] = entry
            self._sqlite_cache._mem._diffs.move_to_end(main_key)

    def record_synthetic_sync(
        self,
        *,
        proof_hash: str,
        task_id: str,
        task_hash: str,
        bend_version: str,
        prompt: str,
        main_code: str,
        proof_code: str,
        reward: float,
        verdict: str,
        verdict_latency_ms: float,
        diff_verified: bool,
        metadata: dict[str, Any],
    ) -> None:
        self._sqlite_synthetic.record_sync(
            SyntheticRecord(
                proof_hash=proof_hash,
                task_id=task_id,
                task_hash=task_hash,
                bend_version=bend_version,
                prompt=prompt,
                main_code=main_code,
                proof_code=proof_code,
                reward=reward,
                verdict=verdict,
                verdict_latency_ms=verdict_latency_ms,
                diff_verified=diff_verified,
                metadata=metadata,
            )
        )

    def stats_sync(self) -> SyntheticStats:
        return self._sqlite_synthetic.stats_sync()

    def iter_synthetic(self, task_id: str | None = None) -> list[dict[str, Any]]:
        return self._sqlite_synthetic.iter_records_sync(task_id=task_id)

    def export_jsonl_sync(
        self, out_path: Path, task_id: str | None = None
    ) -> int:
        return self._sqlite_synthetic.export_jsonl_sync(out_path, task_id=task_id)

    def close_sync(self) -> None:
        self._sqlite_cache.close_sync()
        self._sqlite_synthetic.close_sync()
