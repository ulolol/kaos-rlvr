"""Async PostgreSQL store for verified, zero-divergence synthetic formal rollouts."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import SyntheticStats
from .base import SyntheticRecord

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS synthetic_dataset (
        proof_hash TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        task_hash TEXT NOT NULL,
        bend_version TEXT NOT NULL,
        prompt TEXT NOT NULL,
        main_code TEXT NOT NULL,
        proof_code TEXT NOT NULL,
        reward DOUBLE PRECISION NOT NULL,
        verdict TEXT NOT NULL,
        verdict_latency_ms DOUBLE PRECISION NOT NULL,
        diff_verified BOOLEAN NOT NULL,
        metadata_json TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_syn_task ON synthetic_dataset(task_id)",
)


class PostgresSyntheticStore:
    """Distributed durable synthetic rollout store backed by PostgreSQL."""

    backend_name = "postgresql"

    def __init__(
        self,
        dsn: str | None = None,
        *,
        pool: Any = None,
        min_size: int = 1,
        max_size: int = 8,
    ) -> None:
        if pool is None and not dsn:
            raise ValueError("PostgresSyntheticStore requires either dsn or pool")
        self.dsn = dsn
        self._pool = pool
        self._min_size = min_size
        self._max_size = max_size
        self._schema_ready = False

    async def _get_pool(self) -> Any:
        if self._pool is None:
            try:
                from psycopg_pool import AsyncConnectionPool
            except ImportError as exc:
                raise RuntimeError(
                    "psycopg[binary,pool] is required for PostgresSyntheticStore; "
                    "install with `uv sync --extra distributed`."
                ) from exc
            self._pool = AsyncConnectionPool(
                conninfo=self.dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                open=False,
            )
            await self._pool.open()
        return self._pool

    async def _ensure_schema(self) -> Any:
        pool = await self._get_pool()
        if not self._schema_ready:
            async with pool.connection() as conn:
                for stmt in _SCHEMA_STATEMENTS:
                    await conn.execute(stmt)
                await conn.commit()
            self._schema_ready = True
        return pool

    async def record(self, rec: SyntheticRecord) -> bool:
        if rec.verdict != "PASS":
            return False
        pool = await self._ensure_schema()
        now = datetime.now(timezone.utc)
        async with pool.connection() as conn:
            cur = await conn.execute(
                """
                INSERT INTO synthetic_dataset
                (proof_hash, task_id, task_hash, bend_version, prompt, main_code,
                 proof_code, reward, verdict, verdict_latency_ms, diff_verified,
                 metadata_json, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (proof_hash) DO UPDATE SET diff_verified = TRUE
                WHERE synthetic_dataset.diff_verified = FALSE AND excluded.diff_verified = TRUE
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
                    rec.diff_verified,
                    json.dumps(rec.metadata, sort_keys=True),
                    now,
                ),
            )
            await conn.commit()
            return bool(getattr(cur, "rowcount", 0) > 0)

    async def stats(self) -> SyntheticStats:
        pool = await self._ensure_schema()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT task_id, COUNT(*) FROM synthetic_dataset GROUP BY task_id"
            )
            task_rows = await cur.fetchall()
            vcur = await conn.execute(
                "SELECT DISTINCT bend_version FROM synthetic_dataset ORDER BY bend_version"
            )
            ver_rows = await vcur.fetchall()
        by_task = {str(r[0]): int(r[1]) for r in task_rows}
        return SyntheticStats(
            total_records=sum(by_task.values()),
            by_task=by_task,
            bend_versions=[str(r[0]) for r in ver_rows],
        )

    async def iter_records(
        self, task_id: str | None = None
    ) -> list[dict[str, Any]]:
        pool = await self._ensure_schema()
        query = (
            "SELECT proof_hash, task_id, task_hash, bend_version, prompt, "
            "main_code, proof_code, reward, verdict, verdict_latency_ms, "
            "diff_verified, metadata_json, created_at "
            "FROM synthetic_dataset"
        )
        params: tuple[Any, ...] = ()
        if task_id:
            query += " WHERE task_id = %s"
            params = (task_id,)
        query += " ORDER BY created_at ASC"
        async with pool.connection() as conn:
            cur = await conn.execute(query, params)
            rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            created = r[12]
            created_iso = (
                created.isoformat() if hasattr(created, "isoformat") else str(created)
            )
            out.append(
                {
                    "proof_hash": r[0],
                    "task_id": r[1],
                    "task_hash": r[2],
                    "bend_version": r[3],
                    "prompt": r[4],
                    "main_code": r[5],
                    "proof_code": r[6],
                    "reward": float(r[7]),
                    "verdict": r[8],
                    "verdict_latency_ms": float(r[9]),
                    "diff_verified": bool(r[10]),
                    "metadata": json.loads(r[11]),
                    "created_at": created_iso,
                }
            )
        return out

    async def export_jsonl(
        self, out_path: Path, task_id: str | None = None
    ) -> int:
        records = await self.iter_records(task_id=task_id)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return len(records)

    async def ping(self) -> bool:
        try:
            pool = await self._get_pool()
            async with pool.connection() as conn:
                await conn.execute("SELECT 1")
            return True
        except Exception:
            return False

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
