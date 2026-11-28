"""Async Redis cache backend with optional L1 local LRU read-through."""

from __future__ import annotations

import json
from typing import Any

from ..models import ScoreResult
from .base import DiffCacheEntry
from .sqlite import MemoryCacheBackend


class RedisCacheBackend:
    """Distributed score and differential cache backed by Redis."""

    backend_name = "redis"

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any = None,
        prefix: str = "kaos_rlvr",
        ttl_s: int = 86_400,
        l1_capacity: int = 1024,
    ) -> None:
        if client is None and not redis_url:
            raise ValueError("RedisCacheBackend requires either redis_url or client")
        self.redis_url = redis_url
        self._client = client
        self.prefix = prefix.rstrip(":")
        self.ttl_s = max(1, int(ttl_s))
        self._l1 = MemoryCacheBackend(lru_capacity=l1_capacity) if l1_capacity > 0 else None

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import redis.asyncio as aioredis
            except ImportError as exc:
                raise RuntimeError(
                    "redis package is required for RedisCacheBackend; "
                    "install with `uv sync --extra distributed`."
                ) from exc
            self._client = aioredis.from_url(
                self.redis_url, encoding="utf-8", decode_responses=True
            )
        return self._client

    def _score_key(self, cache_key: str) -> str:
        return f"{self.prefix}:score:{cache_key}"

    def _diff_key(self, main_key: str) -> str:
        return f"{self.prefix}:diff:{main_key}"

    async def get_score(self, cache_key: str) -> ScoreResult | None:
        if self._l1 is not None:
            hit = await self._l1.get_score(cache_key)
            if hit is not None:
                return hit
        raw = await self._get_client().get(self._score_key(cache_key))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        res = ScoreResult.model_validate_json(raw)
        if self._l1 is not None:
            await self._l1.put_score(cache_key, "", res)
        return res.model_copy(update={"cache_hit": True})

    async def put_score(
        self, cache_key: str, bend_version: str, result: ScoreResult
    ) -> None:
        clean = result.model_copy(update={"cache_hit": False})
        if self._l1 is not None:
            await self._l1.put_score(cache_key, bend_version, clean)
        await self._get_client().set(
            self._score_key(cache_key),
            clean.model_dump_json(),
            ex=self.ttl_s,
        )

    async def get_diff(self, main_key: str) -> DiffCacheEntry | None:
        if self._l1 is not None:
            hit = await self._l1.get_diff(main_key)
            if hit is not None:
                return hit
        raw = await self._get_client().get(self._diff_key(main_key))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        entry = DiffCacheEntry(
            passed=bool(data["passed"]),
            native_lines=list(data["native_lines"]),
            js_lines=list(data["js_lines"]),
            summary=str(data["summary"]),
        )
        if self._l1 is not None:
            await self._l1.put_diff(main_key, entry)
        return entry

    async def put_diff(self, main_key: str, entry: DiffCacheEntry) -> None:
        if self._l1 is not None:
            await self._l1.put_diff(main_key, entry)
        payload = json.dumps(
            {
                "passed": entry.passed,
                "native_lines": entry.native_lines,
                "js_lines": entry.js_lines,
                "summary": entry.summary,
            }
        )
        await self._get_client().set(
            self._diff_key(main_key), payload, ex=self.ttl_s
        )

    async def ping(self) -> bool:
        try:
            return bool(await self._get_client().ping())
        except Exception:
            return False

    async def close(self) -> None:
        if self._l1 is not None:
            await self._l1.close()
        if self._client is not None:
            aclose = getattr(self._client, "aclose", None)
            if callable(aclose):
                await aclose()
            else:
                close = getattr(self._client, "close", None)
                if callable(close):
                    res = close()
                    if hasattr(res, "__await__"):
                        await res
