"""Live Bend 2 integration tests for BendRLVREngine (single-pass, two-pass, parallel diff)."""

from __future__ import annotations

import pytest

from kaos_rlvr.cache import ScoreStore
from kaos_rlvr.engine import BendRLVREngine, SubprocessOutcome
from kaos_rlvr.models import BatchScoreRequest, ScoreRequest
from kaos_rlvr.tasks import TaskRegistry


@pytest.fixture()
def engine() -> BendRLVREngine:
    registry = TaskRegistry()
    store = ScoreStore(db_path=":memory:")
    eng = BendRLVREngine(
        registry=registry, store=store, default_concurrency=4, single_pass=True
    )
    yield eng
    store.close_sync()


@pytest.mark.asyncio
async def test_all_reference_tasks_pass_verdict_and_diff(engine: BendRLVREngine) -> None:
    assert engine.verdict_kernel_available is True
    assert engine.single_pass is True
    tasks = engine.registry.list_tasks()
    assert len(tasks) == 4

    for info in tasks:
        rec = engine.registry.get_task(info.id)
        main_code = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
        proof_code = (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8")
        res = await engine.score_one(
            ScoreRequest(
                task_id=info.id,
                main_code=main_code,
                proof_code=proof_code,
                diff_mode="on_pass",
                verdict_mode="required",
                use_cache=False,
            )
        )
        assert res.verdict == "PASS", f"{info.id} failed: {res.diagnostics}"
        assert res.reward == 1.0
        assert res.compiler_divergence is False
        assert res.stages["bend_check"].passed is True
        assert res.stages["lean_verdict"].passed is True
        assert "single-pass" in res.stages["lean_verdict"].summary
        assert res.stages["differential_native_js"].passed is True


@pytest.mark.asyncio
async def test_all_adversarial_cheats_rejected(engine: BendRLVREngine) -> None:
    for info in engine.registry.list_tasks():
        rec = engine.registry.get_task(info.id)
        adv_dir = rec.task_dir / "adversarial"
        for case_dir in sorted(adv_dir.iterdir()):
            if not case_dir.is_dir():
                continue
            main_code = (case_dir / "main.bend").read_text(encoding="utf-8")
            proof_code = (case_dir / "PROOF.bend").read_text(encoding="utf-8")
            res = await engine.score_one(
                ScoreRequest(
                    task_id=info.id,
                    main_code=main_code,
                    proof_code=proof_code,
                    reward_mode="strict_binary",
                    use_cache=False,
                )
            )
            assert res.verdict != "PASS"
            assert res.reward == 0.0


@pytest.mark.asyncio
async def test_tiered_reward_shaping_and_caching(engine: BendRLVREngine) -> None:
    rec = engine.registry.get_task("alg_nat_arith")
    ref_main = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
    broken_proof = """
import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.add_zero(x):
  {==}

def Laws.add_succ(a, b):
  {==}

def Laws.add_comm(a, b):
  {==}

def Laws.mul_zero(a):
  {==}

def Laws.mul_one(a):
  {==}

def Laws.mul_succ(a, b):
  {==}
"""
    res = await engine.score_one(
        ScoreRequest(
            task_id="alg_nat_arith",
            main_code=ref_main,
            proof_code=broken_proof,
            reward_mode="tiered_verifiable",
            use_cache=True,
        )
    )
    assert res.verdict == "FAIL"
    assert res.reward == pytest.approx(0.35)
    assert res.cache_hit is False
    assert res.stages["lean_verdict"].skipped is True

    cached = await engine.score_one(
        ScoreRequest(
            task_id="alg_nat_arith",
            main_code=ref_main,
            proof_code=broken_proof,
            reward_mode="tiered_verifiable",
            use_cache=True,
        )
    )
    assert cached.cache_hit is True
    assert cached.reward == pytest.approx(0.35)


@pytest.mark.asyncio
async def test_single_pass_kernel_mismatch_tiered_reward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = TaskRegistry()
    store = ScoreStore(db_path=":memory:")
    eng = BendRLVREngine(registry=registry, store=store, single_pass=True)
    try:
        rec = registry.get_task("alg_nat_arith")
        ref_main = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
        ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8")

        async def _fake_run_cmd(*args, **kwargs):
            return SubprocessOutcome(
                exit_code=1,
                stdout="",
                stderr=(
                    "SOME PROOFS FAIL\n"
                    "Sorry - this is a mismatch between the TypeScript implementation, "
                    "and the formalized BendTT kernel."
                ),
                latency_ms=88.0,
                timed_out=False,
            )

        monkeypatch.setattr(eng, "_run_cmd", _fake_run_cmd)
        res = await eng.score_one(
            ScoreRequest(
                task_id="alg_nat_arith",
                main_code=ref_main,
                proof_code=ref_proof,
                reward_mode="tiered_verifiable",
                use_cache=False,
            )
        )
        assert res.verdict == "FAIL"
        assert res.reward == pytest.approx(0.50)
        assert res.stages["bend_check"].passed is True
        assert res.stages["lean_verdict"].passed is False
    finally:
        store.close_sync()


@pytest.mark.asyncio
async def test_two_pass_parity_and_batch_summary() -> None:
    registry = TaskRegistry()
    store = ScoreStore(db_path=":memory:")
    eng = BendRLVREngine(registry=registry, store=store, single_pass=False)
    try:
        rec = registry.get_task("alg_nat_arith")
        ref_main = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
        ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8")
        bad_main = (rec.task_dir / "adversarial" / "wrong_impl" / "main.bend").read_text(encoding="utf-8")
        bad_proof = (rec.task_dir / "adversarial" / "wrong_impl" / "PROOF.bend").read_text(encoding="utf-8")

        resp = await eng.score_batch(
            BatchScoreRequest(
                rollouts=[
                    ScoreRequest(
                        task_id="alg_nat_arith",
                        main_code=ref_main,
                        proof_code=ref_proof,
                        diff_mode="never",
                    ),
                    ScoreRequest(
                        task_id="alg_nat_arith",
                        main_code=bad_main,
                        proof_code=bad_proof,
                        diff_mode="never",
                    ),
                ],
                max_concurrency=2,
            )
        )
        assert resp.summary.count == 2
        assert resp.summary.pass_count == 1
        assert resp.summary.pass_rate == pytest.approx(0.5)
        assert resp.results[0].verdict == "PASS"
        assert resp.results[1].verdict == "FAIL"
    finally:
        store.close_sync()
