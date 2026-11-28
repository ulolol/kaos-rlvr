"""FastAPI microservice exposing kaos-RLVR scoring, spec audit, and synthetic data export."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from .engine import BendRLVREngine
from .models import (
    BatchScoreRequest,
    BatchScoreResponse,
    ScoreRequest,
    ScoreResult,
    SpecAuditReport,
    SyntheticStats,
    TaskInfo,
)
from .mutation import SpecAuditor
from .storage.base import CompositeScoreStore
from .storage.factory import create_store_from_env
from .tasks import TaskRegistry


def create_app(
    *,
    tasks_dir: str | None = None,
    db_path: str | None = None,
    cache_url: str | None = None,
    synthetic_url: str | None = None,
    single_pass: bool | None = None,
) -> FastAPI:
    """Create a configured FastAPI instance."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        resolved_tasks = tasks_dir or os.environ.get("KAOS_RLVR_TASKS_DIR")
        registry = TaskRegistry(tasks_dir=resolved_tasks)
        store = create_store_from_env(
            cache_url=cache_url,
            synthetic_url=synthetic_url,
            db_path=db_path,
        )
        engine = BendRLVREngine(
            registry=registry,
            store=store,
            single_pass=single_pass,
        )
        auditor = SpecAuditor(engine=engine, registry=registry)
        app.state.registry = registry
        app.state.store = store
        app.state.engine = engine
        app.state.auditor = auditor
        try:
            yield
        finally:
            await store.close()

    app = FastAPI(
        title="kaos-RLVR",
        version="0.2.0",
        description="Low-latency Bend 2 RLVR scoring engine & synthetic formal-data factory",
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        engine: BendRLVREngine = app.state.engine
        registry: TaskRegistry = app.state.registry
        store: CompositeScoreStore = app.state.store
        pings = await store.ping()
        return {
            "status": "ok" if all(pings.values()) else "degraded",
            "bend_version": engine.bend_version,
            "verdict_kernel_available": engine.verdict_kernel_available,
            "single_pass": engine.single_pass,
            "cache_backend": store.cache_backend_name,
            "synthetic_backend": store.synthetic_backend_name,
            "storage_health": pings,
            "tasks_loaded": len(registry.list_tasks()),
            "default_concurrency": engine.default_concurrency,
        }

    @app.get("/v1/tasks", response_model=list[TaskInfo])
    def list_tasks() -> list[TaskInfo]:
        registry: TaskRegistry = app.state.registry
        return registry.list_tasks()

    @app.get("/v1/tasks/{task_id}", response_model=TaskInfo)
    def get_task(task_id: str) -> TaskInfo:
        registry: TaskRegistry = app.state.registry
        try:
            return registry.get_task(task_id).info
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/tasks/{task_id}/audit", response_model=SpecAuditReport)
    async def audit_task(
        task_id: str,
        max_impl_mutants: int = Query(default=8, ge=1, le=32),
    ) -> SpecAuditReport:
        auditor: SpecAuditor = app.state.auditor
        try:
            return await auditor.audit_task(
                task_id, max_impl_mutants=max_impl_mutants
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/score", response_model=ScoreResult)
    async def score_one(req: ScoreRequest) -> ScoreResult:
        engine: BendRLVREngine = app.state.engine
        try:
            return await engine.score_one(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/score/batch", response_model=BatchScoreResponse)
    async def score_batch(req: BatchScoreRequest) -> BatchScoreResponse:
        engine: BendRLVREngine = app.state.engine
        try:
            return await engine.score_batch(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/synthetic/stats", response_model=SyntheticStats)
    async def synthetic_stats() -> SyntheticStats:
        store: CompositeScoreStore = app.state.store
        return await store.stats()

    @app.get("/v1/synthetic/export", response_class=PlainTextResponse)
    async def synthetic_export(
        task_id: str | None = Query(default=None),
    ) -> PlainTextResponse:
        store: CompositeScoreStore = app.state.store
        records = await store.iter_records(task_id=task_id)
        body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
        return PlainTextResponse(content=body, media_type="application/x-ndjson")

    return app


app = create_app()
