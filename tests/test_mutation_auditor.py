"""Live Bend 2 tests for LAWS.bend mutation testing and reward-hack escape auditing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kaos_rlvr.engine import BendRLVREngine
from kaos_rlvr.mutation import SpecAuditor
from kaos_rlvr.storage.factory import create_store_from_env
from kaos_rlvr.tasks import TaskRegistry


@pytest.mark.asyncio
async def test_hardened_curated_tasks_have_zero_reward_hack_escapes() -> None:
    registry = TaskRegistry()
    store = create_store_from_env(cache_url="memory://", db_path=":memory:")
    engine = BendRLVREngine(registry=registry, store=store, single_pass=True)
    auditor = SpecAuditor(engine=engine, registry=registry)
    try:
        for info in registry.list_tasks():
            rep = await auditor.audit_task(info.id, max_impl_mutants=4, concurrency=4)
            assert rep.total_mutants >= 1
            assert rep.reward_hack_escapes == [], (
                f"{info.id} had unexpected escapes: {rep.reward_hack_escapes}"
            )
            assert rep.law_kill_rate == 1.0
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_auditor_detects_weak_spec_escape(tmp_path: Path) -> None:
    # Build a deliberately weak ledger task missing spend_exact/refund_exact laws
    tasks_root = tmp_path / "tasks"
    tdir = tasks_root / "weak_ledger"
    (tdir / "reference").mkdir(parents=True)
    (tdir / "mutants" / "noop_apply").mkdir(parents=True)

    src_ledger = Path(__file__).resolve().parents[1] / "tasks" / "sm_token_ledger"
    shutil.copy(src_ledger / "SPEC.bend", tdir / "SPEC.bend")
    shutil.copy(src_ledger / "HARNESS.bend", tdir / "HARNESS.bend")
    shutil.copy(src_ledger / "reference" / "main.bend", tdir / "reference" / "main.bend")

    (tdir / "task.json").write_text(
        json.dumps(
            {
                "id": "weak_ledger",
                "title": "Weak Ledger",
                "category": "state_machines",
                "difficulty": "easy",
                "description": "Intentionally underspecified ledger",
                "required_symbols": ["apply", "replay"],
                "expected_outputs": ["100,0", "65,35", "65,35", "80,20", "80,20", "0,100"],
            }
        ),
        encoding="utf-8",
    )
    (tdir / "LAWS.bend").write_text(
        """import Base
import ./SPEC.bend as Spec
import ./main.bend as Main

law step_conserves:
  for s: Spec.State
  for a: Spec.Action
  {Spec.total(Main.apply(s, a)) == Spec.total(s) : Nat}
""",
        encoding="utf-8",
    )
    # Minimal matching reference proof for the weak law
    (tdir / "reference" / "PROOF.bend").write_text(
        src_ledger.joinpath("reference/PROOF.bend")
        .read_text(encoding="utf-8")
        .split("def Laws.replay_conserves")[0],
        encoding="utf-8",
    )

    # No-op bypass satisfies weak step_conserves with {==}
    (tdir / "mutants" / "noop_apply" / "main.bend").write_text(
        """import Base
import ./SPEC.bend as Spec

def apply(s: Spec.State, a: Spec.Action) -> Spec.State:
  s

def replay(acts: List<&2, Spec.Action>, s: Spec.State) -> Spec.State:
  s
""",
        encoding="utf-8",
    )
    (tdir / "mutants" / "noop_apply" / "PROOF.bend").write_text(
        """import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.step_conserves(s, a):
  {==}
""",
        encoding="utf-8",
    )

    registry = TaskRegistry(tasks_dir=tasks_root)
    store = create_store_from_env(cache_url="memory://", db_path=":memory:")
    engine = BendRLVREngine(registry=registry, store=store, single_pass=True)
    auditor = SpecAuditor(engine=engine, registry=registry)
    try:
        rep = await auditor.audit_task("weak_ledger", max_impl_mutants=2)
        assert "noop_apply" in rep.reward_hack_escapes
        noop = next(m for m in rep.mutants if m.name == "noop_apply")
        assert noop.outcome == "KILLED_BY_HARNESS_ONLY"
        assert noop.reward_hack_risk is True
        assert rep.law_kill_rate < 1.0
    finally:
        await store.close()
