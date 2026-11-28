"""Python RLVR Environment wrapper for direct GRPO / PPO / TRL / verl integration."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from .engine import BendRLVREngine
from .models import (
    BatchScoreRequest,
    BatchScoreResponse,
    DiffMode,
    RewardMode,
    ScoreRequest,
    ScoreResult,
    TaskInfo,
    VerdictMode,
)
from .storage.factory import create_store_from_env
from .tasks import TaskRegistry


class BendRLVREnv:
    """In-process RLVR environment exposing sync and async batch reward scoring."""

    def __init__(
        self,
        tasks_dir: Path | str | None = None,
        db_path: Path | str | None = None,
        cache_url: str | None = None,
        synthetic_url: str | None = None,
        reward_mode: RewardMode = "tiered_verifiable",
        diff_mode: DiffMode = "on_pass",
        verdict_mode: VerdictMode = "required",
        max_concurrency: int | None = None,
        single_pass: bool | None = None,
    ) -> None:
        self.registry = TaskRegistry(
            tasks_dir=Path(tasks_dir) if tasks_dir else None
        )
        self.store = create_store_from_env(
            cache_url=cache_url,
            synthetic_url=synthetic_url,
            db_path=db_path,
        )
        self.engine = BendRLVREngine(
            registry=self.registry,
            store=self.store,
            default_concurrency=max_concurrency,
            single_pass=single_pass,
        )
        self.reward_mode = reward_mode
        self.diff_mode = diff_mode
        self.verdict_mode = verdict_mode

    def list_tasks(self) -> list[TaskInfo]:
        return self.registry.list_tasks()

    def get_prompt(self, task_id: str) -> str:
        return self.registry.get_task(task_id).info.prompt

    async def score_async(
        self,
        task_id: str,
        main_code: str,
        proof_code: str,
        *,
        metadata: dict[str, Any] | None = None,
        use_cache: bool = True,
        record_synthetic: bool = True,
    ) -> ScoreResult:
        req = ScoreRequest(
            task_id=task_id,
            main_code=main_code,
            proof_code=proof_code,
            reward_mode=self.reward_mode,
            diff_mode=self.diff_mode,
            verdict_mode=self.verdict_mode,
            use_cache=use_cache,
            record_synthetic=record_synthetic,
            metadata=metadata or {},
        )
        return await self.engine.score_one(req)

    async def score_batch_async(
        self,
        rollouts: list[tuple[str, str, str]],
        *,
        max_concurrency: int | None = None,
        use_cache: bool = True,
        record_synthetic: bool = True,
    ) -> BatchScoreResponse:
        reqs = [
            ScoreRequest(
                task_id=task_id,
                main_code=main_code,
                proof_code=proof_code,
                reward_mode=self.reward_mode,
                diff_mode=self.diff_mode,
                verdict_mode=self.verdict_mode,
                use_cache=use_cache,
                record_synthetic=record_synthetic,
            )
            for task_id, main_code, proof_code in rollouts
        ]
        return await self.engine.score_batch(
            BatchScoreRequest(rollouts=reqs, max_concurrency=max_concurrency)
        )

    def score(
        self,
        task_id: str,
        main_code: str,
        proof_code: str,
        **kwargs: Any,
    ) -> ScoreResult:
        return asyncio.run(self.score_async(task_id, main_code, proof_code, **kwargs))

    def score_batch(
        self,
        rollouts: list[tuple[str, str, str]],
        **kwargs: Any,
    ) -> BatchScoreResponse:
        return asyncio.run(self.score_batch_async(rollouts, **kwargs))

    def export_synthetic_jsonl(
        self, out_path: Path | str, task_id: str | None = None
    ) -> int:
        return asyncio.run(self.store.export_jsonl(Path(out_path), task_id=task_id))

    def close(self) -> None:
        asyncio.run(self.store.close())

    def __enter__(self) -> "BendRLVREnv":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
