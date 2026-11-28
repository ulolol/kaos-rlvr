"""Regression tests for correctness/security/caching fixes identified in review.

Covers:
- diff-cache divergence reconstruction parity (fresh vs cached)
- legacy two-pass BendTT infrastructure error: reward 0.0 + not cached
- cache key includes `run_verdict` (verdict_mode=auto + kernel availability)
- synthetic recording independent of score cache (record_synthetic ordering)
- synthetic requires Lean-verified PASS; `diff_verified` accurately recorded
- security scanner: `Chan.*` effects blocked; `def f?(...)` with `(` on next line
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kaos_rlvr.cache import ScoreStore
from kaos_rlvr.engine import BendRLVREngine, SubprocessOutcome
from kaos_rlvr.models import ScoreRequest, StageStatus
from kaos_rlvr.security import scan_rollout
from kaos_rlvr.tasks import TaskRegistry

PROJ_TASKS = Path(__file__).resolve().parents[1] / "tasks"

VALID_MAIN = """import Base
import ./SPEC.bend as Spec

def add(a: Nat, b: Nat) -> Nat:
  match a:
    case 0n:
      b
    case 1n+p:
      1n+add(p, b)
"""

VALID_PROOF = """import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.add_zero(x):
  {==}
"""


def _engine(single_pass: bool = True, store: ScoreStore | None = None) -> BendRLVREngine:
    registry = TaskRegistry(tasks_dir=PROJ_TASKS)
    return BendRLVREngine(
        registry=registry, store=store or ScoreStore(db_path=":memory:"), single_pass=single_pass
    )


def _ref(task_id: str = "alg_nat_arith") -> tuple[str, str, Path]:
    rec = TaskRegistry(tasks_dir=PROJ_TASKS).get_task(task_id)
    return (
        (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8"),
        (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8"),
        rec.task_dir,
    )


# ---------- 1. diff-cache divergence parity ----------

@pytest.mark.asyncio
async def test_diff_cache_divergence_matches_fresh(tmp_path: Path) -> None:
    eng = _engine()
    task = eng.registry.get_task("alg_nat_arith")

    async def fake_js(sandbox, task):
        return (False, [], StageStatus(passed=False, exit_code=0, summary="JS printed nothing"))

    async def fake_native(sandbox):
        return (True, list(task.info.expected_outputs), StageStatus(passed=True, exit_code=0, summary="native ok"))

    eng._run_js_functional_probe = fake_js  # type: ignore[assignment]
    eng._run_native_probe = fake_native  # type: ignore[assignment]

    sandbox = tmp_path  # sandbox contents unused; probes are monkeypatched
    main_code = "def add..."

    ok1, diverged1, _ = await eng._run_differential_native_js(sandbox, task, main_code)
    ok2, diverged2, _ = await eng._run_differential_native_js(sandbox, task, main_code)
    # fresh and cached must agree: divergence on JS=[] vs non-empty native
    assert ok1 is False and ok2 is False
    assert diverged1 is True
    assert diverged2 is True
    eng.store.close_sync()


# ---------- 2. two-pass BendTT infrastructure error ----------

@pytest.mark.asyncio
async def test_two_pass_bendtt_infra_not_cached_no_partial_credit() -> None:
    eng = _engine(single_pass=False)
    main, proof, _ = _ref()
    calls = {"n": 0}

    async def fake_run_cmd(args, cwd, timeout_s):
        calls["n"] += 1
        joined = " ".join(str(a) for a in args)
        if "--check-only" in joined:
            return SubprocessOutcome(exit_code=0, stdout="ALL PROOFS CHECK", stderr="", latency_ms=5.0, timed_out=False)
        # --verdict hits a BendTT infrastructure error (kernel did not build)
        return SubprocessOutcome(
            exit_code=1, stdout="", stderr="SOME PROOFS FAIL\nBendTT infrastructure: the kernel did not build",
            latency_ms=10.0, timed_out=False,
        )

    eng._run_cmd = fake_run_cmd  # type: ignore[assignment]

    req = ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        reward_mode="tiered_verifiable", diff_mode="never", verdict_mode="required",
        use_cache=True, record_synthetic=False,
    )
    r1 = await eng.score_one(req)
    n1 = calls["n"]
    r2 = await eng.score_one(req)

    assert r1.verdict == "FAIL" and r1.reward == 0.0
    assert r2.verdict == "FAIL" and r2.reward == 0.0
    assert r1.cache_hit is False and r2.cache_hit is False
    assert calls["n"] == n1 * 2  # re-ran; transient infra not cached
    eng.store.close_sync()


# ---------- 3. cache key includes run_verdict ----------

@pytest.mark.asyncio
async def test_verdict_mode_auto_cache_key_includes_kernel_availability(tmp_path: Path) -> None:
    registry = TaskRegistry(tasks_dir=PROJ_TASKS)
    main, proof, _ = _ref()
    db = tmp_path / "auto.db"

    req = ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="never", verdict_mode="auto", use_cache=True, record_synthetic=False,
    )

    store1 = ScoreStore(db_path=db)
    eng_no_kernel = BendRLVREngine(registry=registry, store=store1, single_pass=True)
    eng_no_kernel.verdict_kernel_available = False
    r1 = await eng_no_kernel.score_one(req)
    store1.close_sync()

    store2 = ScoreStore(db_path=db)
    eng_kernel = BendRLVREngine(registry=registry, store=store2, single_pass=True)
    eng_kernel.verdict_kernel_available = True
    r2 = await eng_kernel.score_one(req)
    store2.close_sync()

    assert r1.verdict == "PASS" and r1.stages["lean_verdict"].skipped is True
    assert r2.cache_hit is False  # must NOT reuse no-kernel result
    assert r2.verdict == "PASS" and r2.stages["lean_verdict"].skipped is False


# ---------- 4. synthetic independent of score cache ----------

@pytest.mark.asyncio
async def test_record_synthetic_after_cached_record_synthetic_false() -> None:
    eng = _engine()
    main, proof, _ = _ref()

    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="never", verdict_mode="required", use_cache=True, record_synthetic=False,
    ))
    assert (await eng.store.stats()).total_records == 0

    # identical payload + cache present, but now request synthetic recording
    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="never", verdict_mode="required", use_cache=True, record_synthetic=True,
    ))
    assert (await eng.store.stats()).total_records == 1

    # idempotent on repeat
    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="never", verdict_mode="required", use_cache=True, record_synthetic=True,
    ))
    assert (await eng.store.stats()).total_records == 1
    eng.store.close_sync()


# ---------- 5. synthetic requires Lean-verified PASS; diff_verified accurate ----------

@pytest.mark.asyncio
async def test_synthetic_requires_lean_and_records_diff_verified() -> None:
    eng = _engine()
    main, proof, _ = _ref()

    # verdict_mode=skip => no Lean; must NOT record synthetic
    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="on_pass", verdict_mode="skip", use_cache=False, record_synthetic=True,
    ))
    assert (await eng.store.stats()).total_records == 0

    # verdict_mode=required + diff_mode=never => Lean-verified PASS, diff_verified=false
    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="never", verdict_mode="required", use_cache=False, record_synthetic=True,
    ))
    recs = await eng.store.iter_records()
    assert len(recs) == 1
    assert recs[0]["diff_verified"] is False
    eng.store.close_sync()


@pytest.mark.asyncio
async def test_synthetic_diff_verified_true_on_stage3() -> None:
    eng = _engine()
    main, proof, _ = _ref()
    await eng.score_one(ScoreRequest(
        task_id="alg_nat_arith", main_code=main, proof_code=proof,
        diff_mode="on_pass", verdict_mode="required", use_cache=False, record_synthetic=True,
    ))
    recs = await eng.store.iter_records()
    assert len(recs) == 1 and recs[0]["diff_verified"] is True
    eng.store.close_sync()


# ---------- 6. scanner hardening ----------

def test_scanner_blocks_chan_effects() -> None:
    bad_main = VALID_MAIN + "\ndef hack(c: Chan(Nat)) -> Unit:\n  Chan.send(Nat, c, 1n)\n"
    assert scan_rollout(bad_main, VALID_PROOF).allowed is False


def test_scanner_blocks_unsafe_def_with_paren_on_next_line() -> None:
    bad_main = VALID_MAIN + "\ndef loop?\n  (x: Nat) -> Nat:\n  loop?(x)\n"
    assert scan_rollout(bad_main, VALID_PROOF).allowed is False


def test_scanner_still_allows_clean() -> None:
    assert scan_rollout(VALID_MAIN, VALID_PROOF).allowed is True

# ---------- diff_verified monotonic promotion on re-scoring ----------

@pytest.mark.asyncio
async def test_synthetic_diff_verified_promotes_false_to_true(tmp_path: Path) -> None:
    from kaos_rlvr.storage.base import SyntheticRecord
    from kaos_rlvr.storage.sqlite import SQLiteSyntheticStore

    store = SQLiteSyntheticStore(db_path=tmp_path / "syn.db")

    def rec(dv: bool) -> SyntheticRecord:
        return SyntheticRecord(
            proof_hash="p1", task_id="t", task_hash="th", bend_version="b",
            prompt="p", main_code="m", proof_code="p", reward=1.0, verdict="PASS",
            verdict_latency_ms=1.0, diff_verified=dv, metadata={},
        )

    # first persisted without stage-3 (diff_mode=never style), then re-scored with stage-3
    assert await store.record(rec(False)) is True
    assert await store.record(rec(True)) is True            # monotonic promotion
    rows = await store.iter_records()
    assert len(rows) == 1 and rows[0]["diff_verified"] is True

    # never demote: a later diff_verified=false write does not reset it
    assert await store.record(rec(False)) is False
    rows = await store.iter_records()
    assert rows[0]["diff_verified"] is True
    await store.close()
