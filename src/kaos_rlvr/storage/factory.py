"""URI-driven storage factory for kaos-RLVR."""

from __future__ import annotations

import os
from pathlib import Path

from .base import CacheBackend, CompositeScoreStore, SyntheticStoreBackend
from .postgres_store import PostgresSyntheticStore
from .redis_cache import RedisCacheBackend
from .sqlite import MemoryCacheBackend, SQLiteCacheBackend, SQLiteSyntheticStore

DEFAULT_DB_PATH = Path(__file__).resolve().parents[3] / "data" / "kaos_rlvr.db"


def _parse_sqlite_path(url: str) -> str:
    if url in ("sqlite://", "sqlite:///:memory:"):
        return ":memory:"
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///") :]
    if url.startswith("sqlite://"):
        return url[len("sqlite://") :]
    raise ValueError(f"Unsupported sqlite URL: {url!r}")


def build_cache_backend(
    cache_url: str | None = None,
    *,
    db_path: Path | str | None = None,
    ttl_s: int = 86_400,
    lru_capacity: int = 2048,
) -> CacheBackend:
    if cache_url:
        if cache_url.startswith("memory://"):
            return MemoryCacheBackend(lru_capacity=lru_capacity)
        if cache_url.startswith(("redis://", "rediss://")):
            return RedisCacheBackend(
                redis_url=cache_url, ttl_s=ttl_s, l1_capacity=lru_capacity
            )
        if cache_url.startswith("sqlite://"):
            return SQLiteCacheBackend(
                db_path=_parse_sqlite_path(cache_url), lru_capacity=lru_capacity
            )
        raise ValueError(f"Unsupported KAOS_RLVR_CACHE_URL scheme: {cache_url!r}")
    resolved = db_path if db_path is not None else DEFAULT_DB_PATH
    return SQLiteCacheBackend(db_path=resolved, lru_capacity=lru_capacity)


def build_synthetic_backend(
    synthetic_url: str | None = None,
    *,
    db_path: Path | str | None = None,
) -> SyntheticStoreBackend:
    if synthetic_url:
        if synthetic_url.startswith(("postgresql://", "postgres://")):
            return PostgresSyntheticStore(dsn=synthetic_url)
        if synthetic_url.startswith("sqlite://"):
            return SQLiteSyntheticStore(db_path=_parse_sqlite_path(synthetic_url))
        raise ValueError(
            f"Unsupported KAOS_RLVR_SYNTHETIC_URL scheme: {synthetic_url!r}"
        )
    resolved = db_path if db_path is not None else DEFAULT_DB_PATH
    return SQLiteSyntheticStore(db_path=resolved)


def create_store_from_env(
    *,
    cache_url: str | None = None,
    synthetic_url: str | None = None,
    db_path: Path | str | None = None,
    lru_capacity: int = 2048,
) -> CompositeScoreStore:
    """Build a CompositeScoreStore from explicit arguments or KAOS_RLVR_* env vars."""
    env_db = os.environ.get("KAOS_RLVR_DB")
    resolved_db = db_path if db_path is not None else (env_db or DEFAULT_DB_PATH)
    resolved_cache_url = cache_url or os.environ.get("KAOS_RLVR_CACHE_URL")
    resolved_syn_url = synthetic_url or os.environ.get("KAOS_RLVR_SYNTHETIC_URL")
    ttl_s = int(os.environ.get("KAOS_RLVR_CACHE_TTL_S", "86400"))

    cache_backend = build_cache_backend(
        resolved_cache_url,
        db_path=resolved_db,
        ttl_s=ttl_s,
        lru_capacity=lru_capacity,
    )
    synthetic_backend = build_synthetic_backend(
        resolved_syn_url,
        db_path=resolved_db,
    )
    return CompositeScoreStore(cache=cache_backend, synthetic=synthetic_backend)
