"""Contract tests for Memory, SQLite, Redis, PostgreSQL, S3, and URI factory storage backends."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kaos_rlvr.models import ScoreResult, StageStatus
from kaos_rlvr.storage import (
    CompositeScoreStore,
    DiffCacheEntry,
    MemoryCacheBackend,
    PostgresSyntheticStore,
    RedisCacheBackend,
    S3SyntheticExporter,
    SQLiteCacheBackend,
    SQLiteSyntheticStore,
    SyntheticRecord,
    create_store_from_env,
    parse_s3_uri,
)


class _FakeAsyncRedis:
    def __init__(self) -> None:
        self.kv: dict[str, tuple[str, int | None]] = {}
        self.closed = False

    async def get(self, key: str) -> str | None:
        item = self.kv.get(key)
        return None if item is None else item[0]

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = (value, ex)
        return True

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self.closed = True


class _FakePgCursor:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None, rowcount: int = 0) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakePgConn:
    def __init__(self, rows_by_hash: dict[str, tuple[Any, ...]]) -> None:
        self._db = rows_by_hash
        self.committed = False

    async def execute(self, query: str, params: tuple[Any, ...] = ()) -> _FakePgCursor:
        q = " ".join(query.split())
        if q.startswith("CREATE ") or q == "SELECT 1":
            return _FakePgCursor()
        if q.startswith("INSERT INTO synthetic_dataset"):
            ph = str(params[0])
            if ph in self._db:
                return _FakePgCursor(rowcount=0)
            self._db[ph] = params
            return _FakePgCursor(rowcount=1)
        if "GROUP BY task_id" in q:
            counts: dict[str, int] = {}
            for row in self._db.values():
                tid = str(row[1])
                counts[tid] = counts.get(tid, 0) + 1
            return _FakePgCursor(rows=list(counts.items()))
        if "SELECT DISTINCT bend_version" in q:
            vers = sorted({str(row[3]) for row in self._db.values()})
            return _FakePgCursor(rows=[(v,) for v in vers])
        if q.startswith("SELECT proof_hash, task_id"):
            rows = list(self._db.values())
            if params:
                rows = [r for r in rows if r[1] == params[0]]
            return _FakePgCursor(rows=rows)
        raise AssertionError(f"Unexpected SQL in fake PG: {q}")

    async def commit(self) -> None:
        self.committed = True


class _FakePgConnCtx:
    def __init__(self, rows_by_hash: dict[str, tuple[Any, ...]]) -> None:
        self._conn = _FakePgConn(rows_by_hash)

    async def __aenter__(self) -> _FakePgConn:
        return self._conn

    async def __aexit__(self, *_: object) -> None:
        return None


class _FakePgPool:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[Any, ...]] = {}
        self.closed = False

    def connection(self) -> _FakePgConnCtx:
        return _FakePgConnCtx(self.rows)

    async def close(self) -> None:
        self.closed = True


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        self.objects[(Bucket, Key)] = {
            "body": Body,
            "content_type": ContentType,
        }


def _sample_result() -> ScoreResult:
    return ScoreResult(
        task_id="alg_nat_arith",
        reward=1.0,
        verdict="PASS",
        proof_hash="abc123",
        cache_hit=False,
        compiler_divergence=False,
        total_latency_ms=42.5,
        stages={"lean_verdict": StageStatus(passed=True, latency_ms=40.0)},
        diagnostics=[],
    )


def _sample_record(proof_hash: str = "ph1", task_id: str = "alg_nat_arith") -> SyntheticRecord:
    return SyntheticRecord(
        proof_hash=proof_hash,
        task_id=task_id,
        task_hash="th1",
        bend_version="bend 2.0.40",
        prompt="prompt",
        main_code="def main_fn() -> Nat: 0n",
        proof_code="def proof_fn(): {==}",
        reward=1.0,
        verdict="PASS",
        verdict_latency_ms=95.0,
        diff_verified=True,
        metadata={"epoch": 1},
    )


@pytest.mark.asyncio
async def test_cache_backend_contracts(tmp_path: Path) -> None:
    fake_redis = _FakeAsyncRedis()
    backends = [
        MemoryCacheBackend(lru_capacity=64),
        SQLiteCacheBackend(db_path=tmp_path / "cache.db", lru_capacity=64),
        RedisCacheBackend(client=fake_redis, prefix="test_rlvr", ttl_s=300, l1_capacity=0),
    ]
    sample = _sample_result()
    diff_entry = DiffCacheEntry(
        passed=True, native_lines=["1", "2"], js_lines=["1", "2"], summary="ok"
    )

    for backend in backends:
        assert await backend.ping() is True
        assert await backend.get_score("k1") is None
        await backend.put_score("k1", "bend 2.0.40", sample)
        hit = await backend.get_score("k1")
        assert hit is not None
        assert hit.cache_hit is True
        assert hit.proof_hash == "abc123"

        await backend.put_diff("m1", diff_entry)
        dhit = await backend.get_diff("m1")
        assert dhit == diff_entry
        await backend.close()

    assert "test_rlvr:score:k1" in fake_redis.kv
    assert fake_redis.kv["test_rlvr:score:k1"][1] == 300
    assert fake_redis.closed is True


@pytest.mark.asyncio
async def test_synthetic_backend_contracts(tmp_path: Path) -> None:
    pg_pool = _FakePgPool()
    stores = [
        SQLiteSyntheticStore(db_path=tmp_path / "syn.db"),
        PostgresSyntheticStore(pool=pg_pool),
    ]

    for idx, store in enumerate(stores):
        assert await store.ping() is True
        assert await store.record(_sample_record("p1", "alg_nat_arith")) is True
        # Duplicate proof_hash deduplicated
        assert await store.record(_sample_record("p1", "alg_nat_arith")) is False
        assert await store.record(_sample_record("p2", "sm_token_ledger")) is True
        # Non-PASS records rejected
        bad = SyntheticRecord(
            proof_hash="p_bad",
            task_id="alg_nat_arith",
            task_hash="th1",
            bend_version="bend 2.0.40",
            prompt="p",
            main_code="m",
            proof_code="p",
            reward=0.0,
            verdict="FAIL",
            verdict_latency_ms=10.0,
            diff_verified=False,
        )
        assert await store.record(bad) is False

        st = await store.stats()
        assert st.total_records == 2
        assert st.by_task == {"alg_nat_arith": 1, "sm_token_ledger": 1}
        assert st.bend_versions == ["bend 2.0.40"]

        filtered = await store.iter_records(task_id="sm_token_ledger")
        assert len(filtered) == 1
        assert filtered[0]["proof_hash"] == "p2"

        out_file = tmp_path / f"export_{idx}.jsonl"
        exported = await store.export_jsonl(out_file)
        assert exported == 2
        lines = out_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        await store.close()

    assert pg_pool.closed is True


def test_s3_exporter_shards_and_manifest() -> None:
    assert parse_s3_uri("s3://my-bucket/rlvr/v1") == ("my-bucket", "rlvr/v1")
    with pytest.raises(ValueError):
        parse_s3_uri("http://not-s3/bucket")

    fake_s3 = _FakeS3Client()
    exporter = S3SyntheticExporter(s3_client=fake_s3)
    records = [
        {
            "proof_hash": "a",
            "task_id": "alg_nat_arith",
            "bend_version": "bend 2.0.40",
            "reward": 1.0,
        },
        {
            "proof_hash": "b",
            "task_id": "codec_rle_nat",
            "bend_version": "bend 2.0.40",
            "reward": 1.0,
        },
    ]
    manifest = exporter.export_records(records, "s3://kaos-data/bend2")
    assert manifest["total_records"] == 2
    assert manifest["shard_count"] == 2
    assert manifest["manifest_uri"].startswith("s3://kaos-data/bend2/manifest-")
    # 2 JSONL shards + 1 manifest
    assert len(fake_s3.objects) == 3
    keys = [k for (_, k) in fake_s3.objects]
    assert any("task_id=alg_nat_arith/bend=bend_2.0.40/" in k for k in keys)
    assert any("task_id=codec_rle_nat/bend=bend_2.0.40/" in k for k in keys)
    manifest_key = manifest["manifest_uri"].replace("s3://kaos-data/", "")
    parsed_manifest = json.loads(fake_s3.objects[("kaos-data", manifest_key)]["body"])
    assert parsed_manifest["total_records"] == 2


@pytest.mark.asyncio
async def test_factory_uri_routing(tmp_path: Path) -> None:
    store = create_store_from_env(
        cache_url="memory://",
        synthetic_url=f"sqlite:///{tmp_path / 'syn.db'}",
    )
    assert isinstance(store, CompositeScoreStore)
    assert store.cache_backend_name == "memory"
    assert store.synthetic_backend_name == "sqlite"
    assert await store.ping() == {"cache": True, "synthetic": True}
    await store.close()

    redis_pg = create_store_from_env(
        cache_url="redis://localhost:6379/0",
        synthetic_url="postgresql://user:pass@localhost:5432/rlvr",
    )
    assert redis_pg.cache_backend_name == "redis"
    assert redis_pg.synthetic_backend_name == "postgresql"
    await redis_pg.close()
