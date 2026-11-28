"""Abstract protocols and composite store for pluggable kaos-RLVR storage backends."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ..models import ScoreResult, SyntheticStats


@dataclass(frozen=True, slots=True)
class DiffCacheEntry:
    """Cached result of dual-target Native C vs Node.js differential check."""

    passed: bool
    native_lines: list[str]
    js_lines: list[str]
    summary: str


@dataclass(frozen=True, slots=True)
class SyntheticRecord:
    """Verified rollout record for SFT/RLVR training.

    `diff_verified=True` means Stage-3 Native-vs-JS differential oracle also ran
    and passed; filter on it for a strictly zero-divergence dataset.
    """

    proof_hash: str
    task_id: str
    task_hash: str
    bend_version: str
    prompt: str
    main_code: str
    proof_code: str
    reward: float
    verdict: str
    verdict_latency_ms: float
    diff_verified: bool
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class CacheBackend(Protocol):
    """Protocol for score and differential-harness result caches."""

    backend_name: str

    async def get_score(self, cache_key: str) -> ScoreResult | None: ...

    async def put_score(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None: ...

    async def get_diff(self, main_key: str) -> DiffCacheEntry | None: ...

    async def put_diff(self, main_key: str, entry: DiffCacheEntry) -> None: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


@runtime_checkable
class SyntheticStoreBackend(Protocol):
    """Protocol for durable deduplicated storage of verified synthetic rollouts."""

    backend_name: str

    async def record(self, rec: SyntheticRecord) -> bool: ...

    async def stats(self) -> SyntheticStats: ...

    async def iter_records(
        self, task_id: str | None = None
    ) -> list[dict[str, Any]]: ...

    async def export_jsonl(
        self, out_path: Path, task_id: str | None = None
    ) -> int: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


class CompositeScoreStore:
    """Combines any CacheBackend and SyntheticStoreBackend behind one async facade."""

    def __init__(
        self,
        cache: CacheBackend,
        synthetic: SyntheticStoreBackend,
    ) -> None:
        self.cache = cache
        self.synthetic = synthetic

    @property
    def cache_backend_name(self) -> str:
        return self.cache.backend_name

    @property
    def synthetic_backend_name(self) -> str:
        return self.synthetic.backend_name

    async def get_score(self, cache_key: str) -> ScoreResult | None:
        return await self.cache.get_score(cache_key)

    async def put_score(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        await self.cache.put_score(cache_key, bend_version, result)

    async def get_diff(self, main_key: str) -> DiffCacheEntry | None:
        return await self.cache.get_diff(main_key)

    async def put_diff(self, main_key: str, entry: DiffCacheEntry) -> None:
        await self.cache.put_diff(main_key, entry)

    async def record_synthetic(self, rec: SyntheticRecord) -> bool:
        if rec.verdict != "PASS":
            return False
        return await self.synthetic.record(rec)

    async def stats(self) -> SyntheticStats:
        return await self.synthetic.stats()

    async def iter_records(
        self, task_id: str | None = None
    ) -> list[dict[str, Any]]:
        return await self.synthetic.iter_records(task_id=task_id)

    async def export_jsonl(
        self, out_path: Path, task_id: str | None = None
    ) -> int:
        return await self.synthetic.export_jsonl(out_path, task_id=task_id)

    async def ping(self) -> dict[str, bool]:
        return {
            "cache": await self.cache.ping(),
            "synthetic": await self.synthetic.ping(),
        }

    async def close(self) -> None:
        await self.cache.close()
        await self.synthetic.close()
