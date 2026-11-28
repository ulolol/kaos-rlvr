"""In-memory and SQLite WAL implementations of CacheBackend and SyntheticStoreBackend."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import ScoreResult, SyntheticStats
from .base import DiffCacheEntry, SyntheticRecord


class MemoryCacheBackend:
    """Thread-safe in-memory LRU backend for high-speed single-process caching."""

    backend_name = "memory"

    def __init__(self, lru_capacity: int = 2048) -> None:
        self._lru_capacity = max(64, lru_capacity)
        self._scores: OrderedDict[str, ScoreResult] = OrderedDict()
        self._diffs: OrderedDict[str, DiffCacheEntry] = OrderedDict()
        self._lock = threading.Lock()

    async def get_score(self, cache_key: str) -> ScoreResult | None:
        with self._lock:
            if cache_key not in self._scores:
                return None
            self._scores.move_to_end(cache_key)
            return self._scores[cache_key].model_copy(update={"cache_hit": True})

    async def put_score(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        del bend_version
        clean = result.model_copy(update={"cache_hit": False})
        with self._lock:
            self._scores[cache_key] = clean
            self._scores.move_to_end(cache_key)
            while len(self._scores) > self._lru_capacity:
                self._scores.popitem(last=False)

    async def get_diff(self, main_key: str) -> DiffCacheEntry | None:
        with self._lock:
            if main_key not in self._diffs:
                return None
            self._diffs.move_to_end(main_key)
            return self._diffs[main_key]

    async def put_diff(self, main_key: str, entry: DiffCacheEntry) -> None:
        with self._lock:
            self._diffs[main_key] = entry
            self._diffs.move_to_end(main_key)
            while len(self._diffs) > self._lru_capacity:
                self._diffs.popitem(last=False)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        with self._lock:
            self._scores.clear()
            self._diffs.clear()


def _open_sqlite(db_path: Path | str) -> sqlite3.Connection:
    raw = str(db_path)
    if raw != ":memory:":
        Path(raw).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(raw, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if raw != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


class SQLiteCacheBackend:
    """Two-tier (L1 in-memory LRU + L2 SQLite WAL) score & diff cache."""

    backend_name = "sqlite"

    def __init__(
        self,
        db_path: Path | str,
        lru_capacity: int = 2048,
    ) -> None:
        self.db_path = str(db_path)
        self._mem = MemoryCacheBackend(lru_capacity=lru_capacity)
        self._lock = threading.Lock()
        self._conn = _open_sqlite(self.db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS score_cache (
                    cache_key TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    bend_version TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def get_score_sync(self, cache_key: str) -> ScoreResult | None:
        with self._mem._lock:
            if cache_key in self._mem._scores:
                self._mem._scores.move_to_end(cache_key)
                return self._mem._scores[cache_key].model_copy(
                    update={"cache_hit": True}
                )
        with self._lock:
            row = self._conn.execute(
                "SELECT result_json FROM score_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        result = ScoreResult.model_validate_json(row["result_json"])
        with self._mem._lock:
            self._mem._scores[cache_key] = result
            self._mem._scores.move_to_end(cache_key)
            while len(self._mem._scores) > self._mem._lru_capacity:
                self._mem._scores.popitem(last=False)
        return result.model_copy(update={"cache_hit": True})

    def put_score_sync(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        clean = result.model_copy(update={"cache_hit": False})
        payload = clean.model_dump_json()
        with self._mem._lock:
            self._mem._scores[cache_key] = clean
            self._mem._scores.move_to_end(cache_key)
            while len(self._mem._scores) > self._mem._lru_capacity:
                self._mem._scores.popitem(last=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO score_cache
                (cache_key, task_id, bend_version, result_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cache_key, clean.task_id, bend_version, payload, now),
            )
            self._conn.commit()

    async def get_score(self, cache_key: str) -> ScoreResult | None:
        return self.get_score_sync(cache_key)

    async def put_score(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        self.put_score_sync(cache_key, bend_version, result)

    async def get_diff(self, main_key: str) -> DiffCacheEntry | None:
        return await self._mem.get_diff(main_key)

    async def put_diff(self, main_key: str, entry: DiffCacheEntry) -> None:
        await self._mem.put_diff(main_key, entry)

    async def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def close_sync(self) -> None:
        with self._lock:
            self._conn.close()

    async def close(self) -> None:
        self.close_sync()


class SQLiteSyntheticStore:
    """SQLite WAL durable store for deduplicated verified synthetic rollouts.

    Synthetic rows require Lean-verified `PASS`; `diff_verified` marks Stage-3.
    """

    backend_name = "sqlite"

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn = _open_sqlite(self.db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS synthetic_dataset (
                    proof_hash TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    task_hash TEXT NOT NULL,
                    bend_version TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    main_code TEXT NOT NULL,
                    proof_code TEXT NOT NULL,
                    reward REAL NOT NULL,
                    verdict TEXT NOT NULL,
                    verdict_latency_ms REAL NOT NULL,
                    diff_verified INTEGER NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_syn_task ON synthetic_dataset(task_id)"
            )
            self._conn.commit()

    def record_sync(self, rec: SyntheticRecord) -> bool:
        if rec.verdict != "PASS":
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO synthetic_dataset
                (proof_hash, task_id, task_hash, bend_version, prompt, main_code,
                 proof_code, reward, verdict, verdict_latency_ms, diff_verified,
                 metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(proof_hash) DO UPDATE SET
                    diff_verified = 1
                WHERE synthetic_dataset.diff_verified = 0 AND excluded.diff_verified = 1
                """,
                (
                    rec.proof_hash,
                    rec.task_id,
                    rec.task_hash,
                    rec.bend_version,
                    rec.prompt,
                    rec.main_code,
                    rec.proof_code,
                    rec.reward,
                    rec.verdict,
                    rec.verdict_latency_ms,
                    1 if rec.diff_verified else 0,
                    json.dumps(rec.metadata, sort_keys=True),
                    now,
                ),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def stats_sync(self) -> SyntheticStats:
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id, COUNT(*) AS cnt FROM synthetic_dataset GROUP BY task_id"
            ).fetchall()
            vers = self._conn.execute(
                "SELECT DISTINCT bend_version FROM synthetic_dataset ORDER BY bend_version"
            ).fetchall()
        by_task = {r["task_id"]: int(r["cnt"]) for r in rows}
        return SyntheticStats(
            total_records=sum(by_task.values()),
            by_task=by_task,
            bend_versions=[r["bend_version"] for r in vers],
        )

    def iter_records_sync(self, task_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT proof_hash, task_id, task_hash, bend_version, prompt, "
            "main_code, proof_code, reward, verdict, verdict_latency_ms, "
            "diff_verified, metadata_json, created_at "
            "FROM synthetic_dataset"
        )
        params: tuple[Any, ...] = ()
        if task_id:
            query += " WHERE task_id = ?"
            params = (task_id,)
        query += " ORDER BY created_at ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "proof_hash": r["proof_hash"],
                "task_id": r["task_id"],
                "task_hash": r["task_hash"],
                "bend_version": r["bend_version"],
                "prompt": r["prompt"],
                "main_code": r["main_code"],
                "proof_code": r["proof_code"],
                "reward": r["reward"],
                "verdict": r["verdict"],
                "verdict_latency_ms": r["verdict_latency_ms"],
                "diff_verified": bool(r["diff_verified"]),
                "metadata": json.loads(r["metadata_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def export_jsonl_sync(
        self, out_path: Path, task_id: str | None = None
    ) -> int:
        records = self.iter_records_sync(task_id=task_id)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return len(records)

    async def record(self, rec: SyntheticRecord) -> bool:
        return self.record_sync(rec)

    async def stats(self) -> SyntheticStats:
        return self.stats_sync()

    async def iter_records(
        self, task_id: str | None = None
    ) -> list[dict[str, Any]]:
        return self.iter_records_sync(task_id=task_id)

    async def export_jsonl(
        self, out_path: Path, task_id: str | None = None
    ) -> int:
        return self.export_jsonl_sync(out_path, task_id=task_id)

    async def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def close_sync(self) -> None:
        with self._lock:
            self._conn.close()

    async def close(self) -> None:
        self.close_sync()
