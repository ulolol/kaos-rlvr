"""Async Bend 2 RLVR scoring engine with single-pass --verdict & parallel Native-vs-JS differential checking."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import signal
import statistics
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .cache import ScoreStore
from .models import (
    BatchScoreRequest,
    BatchScoreResponse,
    BatchSummary,
    ScoreRequest,
    ScoreResult,
    StageStatus,
)
from .security import scan_rollout
from .storage.base import CompositeScoreStore, DiffCacheEntry, SyntheticRecord
from .tasks import TaskRecord, TaskRegistry

DEFAULT_TIMEOUT_CHECK_S = 10.0
DEFAULT_TIMEOUT_VERDICT_S = 20.0
DEFAULT_TIMEOUT_COMPILE_S = 30.0
DEFAULT_TIMEOUT_RUN_S = 5.0

_KERNEL_MISMATCH_MARKER = "mismatch between the TypeScript implementation"
_INFRA_ERROR_MARKER = "BendTT infrastructure:"


@dataclass(slots=True)
class SubprocessOutcome:
    exit_code: int | None
    stdout: str
    stderr: str
    latency_ms: float
    timed_out: bool


def _sha256(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def _resolve_binary(name: str, env_override: str | None, fallbacks: list[Path]) -> str:
    if env_override:
        p = Path(env_override).expanduser()
        if p.is_file():
            return str(p)
    found = shutil.which(name)
    if found:
        return found
    for fb in fallbacks:
        if fb.is_file():
            return str(fb)
    raise FileNotFoundError(
        f"Required executable '{name}' not found on PATH or fallbacks."
    )


class BendRLVREngine:
    """Multi-stage async scoring engine for Bend 2 vericoding rollouts."""

    def __init__(
        self,
        registry: TaskRegistry | None = None,
        store: CompositeScoreStore | ScoreStore | None = None,
        bend_bin: str | None = None,
        node_bin: str | None = None,
        default_concurrency: int | None = None,
        single_pass: bool | None = None,
    ) -> None:
        self.registry = registry or TaskRegistry()
        self.store: CompositeScoreStore = store or ScoreStore()
        self.bend_bin = _resolve_binary(
            "bend",
            bend_bin or os.environ.get("KAOS_RLVR_BEND_BIN"),
            [Path.home() / ".bend" / "bin" / "bend"],
        )
        self.node_bin = _resolve_binary(
            "node",
            node_bin or os.environ.get("KAOS_RLVR_NODE_BIN"),
            [Path("/opt/homebrew/bin/node"), Path("/usr/local/bin/node")],
        )
        self.lean_bin = shutil.which(
            "lean",
            path=f"{Path.home() / '.elan' / 'bin'}:{os.environ.get('PATH', '')}",
        )
        cpu_count = os.cpu_count() or 4
        self.default_concurrency = default_concurrency or min(8, max(2, cpu_count // 2))
        if single_pass is None:
            self.single_pass = os.environ.get("KAOS_RLVR_SINGLE_PASS", "1") != "0"
        else:
            self.single_pass = single_pass
        self.bend_version = self._probe_bend_version()
        self.verdict_kernel_available = self._probe_kernel_available()

    def _subprocess_env(self) -> dict[str, str]:
        home = str(Path.home())
        base_path = os.environ.get("PATH", "/usr/bin:/bin")
        extra_bins = [
            str(Path(self.bend_bin).parent),
            str(Path.home() / ".bend" / "bin"),
            str(Path.home() / ".elan" / "bin"),
            str(Path(self.node_bin).parent),
        ]
        merged_path = ":".join(dict.fromkeys([*extra_bins, *base_path.split(":")]))
        env = {
            "PATH": merged_path,
            "HOME": home,
            "BEND_NO_TELEMETRY": "1",
        }
        # Preserve locale + temp-dir settings the toolchain relies on.
        for key in ("TMPDIR", "LANG", "LC_ALL", "TZ"):
            if os.environ.get(key):
                env[key] = os.environ[key]
        if "BEND_HOME" in os.environ:
            env["BEND_HOME"] = os.environ["BEND_HOME"]
        if "BENDTT" in os.environ:
            env["BENDTT"] = os.environ["BENDTT"]
        return env

    def _probe_bend_version(self) -> str:
        import subprocess

        try:
            proc = subprocess.run(
                [self.bend_bin, "version"],
                env=self._subprocess_env(),
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            out = (proc.stdout or proc.stderr).strip()
            return out.splitlines()[0] if out else "unknown"
        except Exception:
            return "unknown"

    def _probe_kernel_available(self) -> bool:
        if os.environ.get("BENDTT"):
            return Path(os.environ["BENDTT"]).is_file()
        bendtt_dir = Path(os.environ.get("BEND_HOME", Path.home() / ".bend")) / "bendtt"
        if bendtt_dir.is_dir():
            for child in bendtt_dir.rglob("*"):
                if child.is_file() and os.access(child, os.X_OK):
                    return True
        return self.lean_bin is not None

    async def _run_cmd(
        self,
        args: list[str],
        cwd: Path,
        timeout_s: float,
    ) -> SubprocessOutcome:
        t0 = time.perf_counter()
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(cwd),
            env=self._subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_s
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return SubprocessOutcome(
                exit_code=proc.returncode,
                stdout=stdout_b.decode("utf-8", errors="replace"),
                stderr=stderr_b.decode("utf-8", errors="replace"),
                latency_ms=round(dt_ms, 3),
                timed_out=False,
            )
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.communicate()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return SubprocessOutcome(
                exit_code=None,
                stdout="",
                stderr=f"Process timed out after {timeout_s:.1f}s",
                latency_ms=round(dt_ms, 3),
                timed_out=True,
            )

    @staticmethod
    def _proof_passed(outcome: SubprocessOutcome) -> bool:
        if outcome.timed_out or outcome.exit_code != 0:
            return False
        combined = f"{outcome.stdout}\n{outcome.stderr}"
        if "SOME PROOFS FAIL" in combined:
            return False
        return "ALL PROOFS CHECK" in outcome.stdout

    @staticmethod
    def _parse_lines(text: str) -> list[str]:
        return [line.rstrip("\r") for line in text.splitlines() if line.strip() != ""]

    async def _run_js_functional_probe(
        self,
        sandbox: Path,
        task: TaskRecord,
    ) -> tuple[bool, list[str], StageStatus]:
        comp = await self._run_cmd(
            [self.bend_bin, "HARNESS.bend", "-o", "harness.js"],
            cwd=sandbox,
            timeout_s=DEFAULT_TIMEOUT_COMPILE_S,
        )
        if comp.timed_out or comp.exit_code != 0:
            return (
                False,
                [],
                StageStatus(
                    passed=False,
                    timed_out=comp.timed_out,
                    latency_ms=comp.latency_ms,
                    exit_code=comp.exit_code,
                    summary="JS compile failed",
                    stderr=(comp.stderr or comp.stdout)[:800],
                ),
            )
        run = await self._run_cmd(
            [self.node_bin, "harness.js"],
            cwd=sandbox,
            timeout_s=DEFAULT_TIMEOUT_RUN_S,
        )
        lines = self._parse_lines(run.stdout)
        ok = (
            not run.timed_out
            and run.exit_code == 0
            and lines == task.info.expected_outputs
        )
        summary = (
            "JS harness matched expected outputs"
            if ok
            else f"JS harness mismatch (got {lines}, expected {task.info.expected_outputs})"
        )
        return (
            ok,
            lines,
            StageStatus(
                passed=ok,
                timed_out=run.timed_out,
                latency_ms=round(comp.latency_ms + run.latency_ms, 3),
                exit_code=run.exit_code,
                summary=summary,
                stderr=(run.stderr or "")[:800],
            ),
        )

    async def _run_native_probe(
        self, sandbox: Path
    ) -> tuple[bool, list[str], StageStatus]:
        comp = await self._run_cmd(
            [self.bend_bin, "HARNESS.bend", "-o", "harness_bin"],
            cwd=sandbox,
            timeout_s=DEFAULT_TIMEOUT_COMPILE_S,
        )
        if comp.timed_out or comp.exit_code != 0:
            return (
                False,
                [],
                StageStatus(
                    passed=False,
                    timed_out=comp.timed_out,
                    latency_ms=comp.latency_ms,
                    exit_code=comp.exit_code,
                    summary="Native clang compile failed",
                    stderr=(comp.stderr or comp.stdout)[:800],
                ),
            )
        run = await self._run_cmd(
            [str(sandbox / "harness_bin")],
            cwd=sandbox,
            timeout_s=DEFAULT_TIMEOUT_RUN_S,
        )
        lines = self._parse_lines(run.stdout)
        ok = not run.timed_out and run.exit_code == 0
        return (
            ok,
            lines,
            StageStatus(
                passed=ok,
                timed_out=run.timed_out,
                latency_ms=round(comp.latency_ms + run.latency_ms, 3),
                exit_code=run.exit_code,
                summary="Native binary executed" if ok else "Native binary execution failed",
                stderr=(run.stderr or "")[:800],
            ),
        )

    async def _run_differential_native_js(
        self,
        sandbox: Path,
        task: TaskRecord,
        main_code: str,
    ) -> tuple[bool, bool, StageStatus]:
        """Run JS and Native harness probes concurrently and compare against oracle."""
        main_key = _sha256(self.bend_version, task.info.task_hash, main_code)
        cached = await self.store.get_diff(main_key)
        if cached is not None:
            # Reconstruct divergence exactly as the fresh path computes it:
            # `js_lines != native_lines`. Do NOT require non-empty lists, or a
            # cached divergence (e.g. JS produced nothing) would silently become
            # a plain FAIL on cache hit.
            diverged = cached.js_lines != cached.native_lines
            return (
                cached.passed,
                diverged,
                StageStatus(
                    passed=cached.passed,
                    latency_ms=0.0,
                    exit_code=0 if cached.passed else 1,
                    summary=f"[diff-cache] {cached.summary}",
                ),
            )

        t0 = time.perf_counter()
        (js_ok, js_lines, js_stage), (nat_ok, native_lines, nat_stage) = (
            await asyncio.gather(
                self._run_js_functional_probe(sandbox, task),
                self._run_native_probe(sandbox),
            )
        )
        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if js_stage.timed_out or nat_stage.timed_out:
            return (
                False,
                False,
                StageStatus(
                    passed=False,
                    timed_out=True,
                    latency_ms=total_ms,
                    exit_code=None,
                    summary="Differential stage timed out",
                    stderr=(nat_stage.stderr or js_stage.stderr)[:800],
                ),
            )

        if not nat_ok:
            diverged = js_stage.exit_code == 0
            return (
                False,
                diverged,
                StageStatus(
                    passed=False,
                    latency_ms=total_ms,
                    exit_code=nat_stage.exit_code,
                    summary=nat_stage.summary,
                    stderr=nat_stage.stderr,
                ),
            )

        if js_stage.exit_code != 0:
            return (
                False,
                True,
                StageStatus(
                    passed=False,
                    latency_ms=total_ms,
                    exit_code=js_stage.exit_code,
                    summary="Compiler backend divergence: Native passed but JS failed",
                    stderr=js_stage.stderr,
                ),
            )

        if js_lines != native_lines:
            summary = f"Compiler backend divergence! JS={js_lines} vs Native={native_lines}"
            await self.store.put_diff(
                main_key,
                DiffCacheEntry(
                    passed=False,
                    native_lines=native_lines,
                    js_lines=js_lines,
                    summary=summary,
                ),
            )
            return (
                False,
                True,
                StageStatus(
                    passed=False,
                    latency_ms=total_ms,
                    exit_code=1,
                    summary=summary,
                ),
            )

        if not js_ok or native_lines != task.info.expected_outputs:
            summary = (
                f"Harness outputs matched across Native & JS ({native_lines}) "
                f"but failed expected oracle ({task.info.expected_outputs})"
            )
            await self.store.put_diff(
                main_key,
                DiffCacheEntry(
                    passed=False,
                    native_lines=native_lines,
                    js_lines=js_lines,
                    summary=summary,
                ),
            )
            return (
                False,
                False,
                StageStatus(
                    passed=False,
                    latency_ms=total_ms,
                    exit_code=1,
                    summary=summary,
                ),
            )

        summary = f"Native & JS matched oracle ({len(native_lines)} lines, parallel)"
        await self.store.put_diff(
            main_key,
            DiffCacheEntry(
                passed=True,
                native_lines=native_lines,
                js_lines=js_lines,
                summary=summary,
            ),
        )
        return (
            True,
            False,
            StageStatus(
                passed=True,
                latency_ms=total_ms,
                exit_code=0,
                summary=summary,
            ),
        )

    async def _probe_tiered_fallback(
        self, sandbox: Path, task: TaskRecord
    ) -> tuple[float, dict[str, StageStatus]]:
        extra: dict[str, StageStatus] = {}
        main_chk = await self._run_cmd(
            [self.bend_bin, "main.bend", "--check-only"],
            cwd=sandbox,
            timeout_s=DEFAULT_TIMEOUT_CHECK_S,
        )
        main_ok = not main_chk.timed_out and main_chk.exit_code == 0
        extra["main_check"] = StageStatus(
            passed=main_ok,
            timed_out=main_chk.timed_out,
            latency_ms=main_chk.latency_ms,
            exit_code=main_chk.exit_code,
            summary="main.bend checked"
            if main_ok
            else (main_chk.stderr or main_chk.stdout).strip()[:400],
        )
        if not main_ok:
            return 0.0, extra
        js_ok, _, js_stage = await self._run_js_functional_probe(sandbox, task)
        extra["functional_js"] = js_stage
        return (0.35 if js_ok else 0.15), extra

    async def score_one(self, req: ScoreRequest) -> ScoreResult:
        t_start = time.perf_counter()
        task = self.registry.get_task(req.task_id)
        proof_hash = _sha256(task.info.task_hash, req.main_code, req.proof_code)
        # run_verdict determines whether Lean kernel checking happens; it is part
        # of the result and must be part of the cache key (esp. verdict_mode="auto"
        # + verdict_kernel_available toggling).
        run_verdict = req.verdict_mode == "required" or (
            req.verdict_mode == "auto" and self.verdict_kernel_available
        )
        cache_key = _sha256(
            self.bend_version,
            proof_hash,
            req.reward_mode,
            req.diff_mode,
            req.verdict_mode,
            "sp1" if self.single_pass else "sp0",
            "rv1" if run_verdict else "rv0",
        )

        if req.use_cache:
            cached = await self.store.get_score(cache_key)
            if cached is not None:
                # Synthetic recording is independent of score caching and idempotent.
                await self._maybe_record_synthetic(req, task, cached, proof_hash, run_verdict)
                return cached

        stages: dict[str, StageStatus] = {}
        diagnostics: list[str] = []

        # Stage 0: Static anti-reward-hacking policy scan
        t0 = time.perf_counter()
        policy = scan_rollout(req.main_code, req.proof_code)
        stages["static_policy"] = StageStatus(
            passed=policy.allowed,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            exit_code=0 if policy.allowed else 1,
            summary="Clean" if policy.allowed else "; ".join(policy.violations),
        )
        if not policy.allowed:
            diagnostics.extend(policy.violations)
            result = ScoreResult(
                task_id=req.task_id,
                reward=0.0,
                verdict="REJECTED_POLICY",
                proof_hash=proof_hash,
                cache_hit=False,
                compiler_divergence=False,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
                stages=stages,
                diagnostics=diagnostics,
            )
            if req.use_cache:
                await self.store.put_score(cache_key, self.bend_version, result)
            return result

        # Materialize ephemeral sandbox
        with tempfile.TemporaryDirectory(prefix="kaos_rlvr_") as tmp_dir:
            sandbox = Path(tmp_dir)
            self.registry.materialize_sandbox(
                task, req.main_code, req.proof_code, sandbox
            )

            if self.single_pass and run_verdict:
                # Single-pass Stage 1+2: bend --verdict runs TS checker then Lean kernel in one process
                vrd = await self._run_cmd(
                    [self.bend_bin, "PROOF.bend", "--verdict"],
                    cwd=sandbox,
                    timeout_s=DEFAULT_TIMEOUT_VERDICT_S,
                )
                if vrd.timed_out:
                    stages["bend_check"] = StageStatus(
                        passed=False,
                        timed_out=True,
                        latency_ms=vrd.latency_ms,
                        exit_code=None,
                        summary="Single-pass --verdict timed out",
                    )
                    stages["lean_verdict"] = StageStatus(
                        passed=False, timed_out=True, latency_ms=vrd.latency_ms
                    )
                    return ScoreResult(
                        task_id=req.task_id,
                        reward=0.0,
                        verdict="TIMEOUT",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=["Single-pass --verdict timed out"],
                    )

                vrd_ok = self._proof_passed(vrd)
                combined = f"{vrd.stdout}\n{vrd.stderr}"
                if vrd_ok:
                    stages["bend_check"] = StageStatus(
                        passed=True,
                        latency_ms=0.0,
                        exit_code=0,
                        summary="Verified in single-pass --verdict",
                    )
                    stages["lean_verdict"] = StageStatus(
                        passed=True,
                        latency_ms=vrd.latency_ms,
                        exit_code=0,
                        summary="ALL PROOFS CHECK (--verdict single-pass)",
                    )
                elif _KERNEL_MISMATCH_MARKER in combined:
                    stages["bend_check"] = StageStatus(
                        passed=True,
                        latency_ms=0.0,
                        exit_code=0,
                        summary="TS check passed; Lean kernel reported mismatch",
                    )
                    stages["lean_verdict"] = StageStatus(
                        passed=False,
                        latency_ms=vrd.latency_ms,
                        exit_code=vrd.exit_code,
                        summary=combined.strip()[:400],
                        stderr=vrd.stderr[:800],
                    )
                    diagnostics.append(combined.strip()[:800])
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=0.50 if req.reward_mode == "tiered_verifiable" else 0.0,
                        verdict="FAIL",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    if req.use_cache:
                        await self.store.put_score(cache_key, self.bend_version, result)
                    return result
                elif _INFRA_ERROR_MARKER in combined:
                    stages["bend_check"] = StageStatus(
                        passed=True,
                        latency_ms=0.0,
                        exit_code=0,
                        summary="TS check passed; BendTT Lean infrastructure error",
                    )
                    stages["lean_verdict"] = StageStatus(
                        passed=False,
                        latency_ms=vrd.latency_ms,
                        exit_code=vrd.exit_code,
                        summary=combined.strip()[:400],
                        stderr=vrd.stderr[:800],
                    )
                    diagnostics.append(combined.strip()[:800])
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=0.0,
                        verdict="FAIL",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    return result
                else:
                    # TS check failed fast without invoking Lean
                    err_txt = (vrd.stderr or vrd.stdout).strip()
                    stages["bend_check"] = StageStatus(
                        passed=False,
                        latency_ms=vrd.latency_ms,
                        exit_code=vrd.exit_code,
                        summary=err_txt[:400],
                        stderr=vrd.stderr[:800],
                    )
                    stages["lean_verdict"] = StageStatus(
                        passed=False,
                        skipped=True,
                        summary="Skipped: TS check failed in single-pass",
                    )
                    diagnostics.append(err_txt[:800])
                    reward = 0.0
                    if req.reward_mode == "tiered_verifiable":
                        reward, extra_stages = await self._probe_tiered_fallback(
                            sandbox, task
                        )
                        stages.update(extra_stages)
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=reward,
                        verdict="FAIL",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    if req.use_cache:
                        await self.store.put_score(cache_key, self.bend_version, result)
                    return result
            else:
                # Two-pass mode (legacy or verdict_mode=skip)
                chk = await self._run_cmd(
                    [self.bend_bin, "PROOF.bend", "--check-only"],
                    cwd=sandbox,
                    timeout_s=DEFAULT_TIMEOUT_CHECK_S,
                )
                chk_ok = self._proof_passed(chk)
                stages["bend_check"] = StageStatus(
                    passed=chk_ok,
                    timed_out=chk.timed_out,
                    latency_ms=chk.latency_ms,
                    exit_code=chk.exit_code,
                    summary="ALL PROOFS CHECK"
                    if chk_ok
                    else (chk.stderr or chk.stdout).strip()[:400],
                    stderr=chk.stderr[:800] if not chk_ok else "",
                )

                if chk.timed_out:
                    return ScoreResult(
                        task_id=req.task_id,
                        reward=0.0,
                        verdict="TIMEOUT",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=["Stage 1 bend_check timed out"],
                    )

                if not chk_ok:
                    diagnostics.append((chk.stderr or chk.stdout).strip()[:800])
                    reward = 0.0
                    if req.reward_mode == "tiered_verifiable":
                        reward, extra_stages = await self._probe_tiered_fallback(
                            sandbox, task
                        )
                        stages.update(extra_stages)
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=reward,
                        verdict="FAIL",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    if req.use_cache:
                        await self.store.put_score(cache_key, self.bend_version, result)
                    return result

                if run_verdict:
                    vrd = await self._run_cmd(
                        [self.bend_bin, "PROOF.bend", "--verdict"],
                        cwd=sandbox,
                        timeout_s=DEFAULT_TIMEOUT_VERDICT_S,
                    )
                    vrd_ok = self._proof_passed(vrd)
                    stages["lean_verdict"] = StageStatus(
                        passed=vrd_ok,
                        timed_out=vrd.timed_out,
                        latency_ms=vrd.latency_ms,
                        exit_code=vrd.exit_code,
                        summary="ALL PROOFS CHECK (--verdict)"
                        if vrd_ok
                        else (vrd.stderr or vrd.stdout).strip()[:400],
                        stderr=vrd.stderr[:800] if not vrd_ok else "",
                    )
                    if vrd.timed_out:
                        return ScoreResult(
                            task_id=req.task_id,
                            reward=0.0,
                            verdict="TIMEOUT",
                            proof_hash=proof_hash,
                            cache_hit=False,
                            compiler_divergence=False,
                            total_latency_ms=round(
                                (time.perf_counter() - t_start) * 1000.0, 3
                            ),
                            stages=stages,
                            diagnostics=["Stage 2 lean_verdict timed out"],
                        )
                    vrd_combined = f"{vrd.stdout}\n{vrd.stderr}"
                    if not vrd_ok and _INFRA_ERROR_MARKER in vrd_combined:
                        # BendTT infrastructure error: not a proof outcome; do not
                        # award partial credit and do not cache transient failures.
                        diagnostics.append(vrd_combined.strip()[:800])
                        return ScoreResult(
                            task_id=req.task_id,
                            reward=0.0,
                            verdict="FAIL",
                            proof_hash=proof_hash,
                            cache_hit=False,
                            compiler_divergence=False,
                            total_latency_ms=round(
                                (time.perf_counter() - t_start) * 1000.0, 3
                            ),
                            stages=stages,
                            diagnostics=diagnostics,
                        )
                    if not vrd_ok:
                        diagnostics.append((vrd.stderr or vrd.stdout).strip()[:800])
                        result = ScoreResult(
                            task_id=req.task_id,
                            reward=0.50 if req.reward_mode == "tiered_verifiable" else 0.0,
                            verdict="FAIL",
                            proof_hash=proof_hash,
                            cache_hit=False,
                            compiler_divergence=False,
                            total_latency_ms=round(
                                (time.perf_counter() - t_start) * 1000.0, 3
                            ),
                            stages=stages,
                            diagnostics=diagnostics,
                        )
                        if req.use_cache:
                            await self.store.put_score(
                                cache_key, self.bend_version, result
                            )
                        return result
                else:
                    stages["lean_verdict"] = StageStatus(
                        passed=True,
                        skipped=True,
                        summary="Skipped per verdict_mode",
                    )

            # Stage 3: Dual-target Native C vs JS parallel differential check
            if req.diff_mode in ("on_pass", "always"):
                diff_ok, diverged, diff_stage = await self._run_differential_native_js(
                    sandbox, task, req.main_code
                )
                stages["differential_native_js"] = diff_stage
                if diverged:
                    diagnostics.append(diff_stage.summary)
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=0.0,
                        verdict="COMPILER_DIVERGENCE",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=True,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    if req.use_cache:
                        await self.store.put_score(cache_key, self.bend_version, result)
                    return result
                if not diff_ok:
                    diagnostics.append(diff_stage.summary)
                    result = ScoreResult(
                        task_id=req.task_id,
                        reward=0.80 if req.reward_mode == "tiered_verifiable" else 0.0,
                        verdict="FAIL",
                        proof_hash=proof_hash,
                        cache_hit=False,
                        compiler_divergence=False,
                        total_latency_ms=round(
                            (time.perf_counter() - t_start) * 1000.0, 3
                        ),
                        stages=stages,
                        diagnostics=diagnostics,
                    )
                    if req.use_cache:
                        await self.store.put_score(cache_key, self.bend_version, result)
                    return result
            else:
                stages["differential_native_js"] = StageStatus(
                    passed=True,
                    skipped=True,
                    summary="Skipped per diff_mode=never",
                )

        # All requested gates passed!
        result = ScoreResult(
            task_id=req.task_id,
            reward=1.0,
            verdict="PASS",
            proof_hash=proof_hash,
            cache_hit=False,
            compiler_divergence=False,
            total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 3),
            stages=stages,
            diagnostics=diagnostics,
        )
        if req.use_cache:
            await self.store.put_score(cache_key, self.bend_version, result)
        await self._maybe_record_synthetic(req, task, result, proof_hash, run_verdict)
        return result

    async def _maybe_record_synthetic(
        self,
        req: ScoreRequest,
        task: TaskRecord,
        result: ScoreResult,
        proof_hash: str,
        run_verdict: bool,
    ) -> bool:
        """Record a PASS into the synthetic store, independent of score caching.

        Requires `record_synthetic`, a full `PASS`, `run_verdict`, and an actual
        Lean kernel check (`lean_verdict` passed + not skipped). Idempotent via
        proof-hash dedup, so cache hits and concurrent duplicates are safe.
        """
        if not req.record_synthetic:
            return False
        if result.verdict != "PASS" or not run_verdict:
            return False
        lean = result.stages.get("lean_verdict")
        if not (lean and lean.passed and not lean.skipped):
            return False
        diff = result.stages.get("differential_native_js")
        diff_verified = bool(diff and diff.passed and not diff.skipped)
        verdict_latency_ms = float(lean.latency_ms) if lean else 0.0
        return await self.store.record_synthetic(
            SyntheticRecord(
                proof_hash=proof_hash,
                task_id=req.task_id,
                task_hash=task.info.task_hash,
                bend_version=self.bend_version,
                prompt=task.info.prompt,
                main_code=req.main_code,
                proof_code=req.proof_code,
                reward=result.reward,
                verdict=result.verdict,
                verdict_latency_ms=verdict_latency_ms,
                diff_verified=diff_verified,
                metadata=req.metadata,
            )
        )

    async def score_batch(self, req: BatchScoreRequest) -> BatchScoreResponse:
        t0 = time.perf_counter()
        concurrency = req.max_concurrency or self.default_concurrency
        sem = asyncio.Semaphore(concurrency)

        async def _guarded(item: ScoreRequest) -> ScoreResult:
            async with sem:
                return await self.score_one(item)

        results = await asyncio.gather(*(_guarded(r) for r in req.rollouts))
        wall_ms = (time.perf_counter() - t0) * 1000.0
        latencies = sorted(r.total_latency_ms for r in results)
        count = len(results)
        pass_count = sum(1 for r in results if r.verdict == "PASS")
        cache_hits = sum(1 for r in results if r.cache_hit)
        divergences = sum(1 for r in results if r.compiler_divergence)
        p50 = statistics.median(latencies) if latencies else 0.0
        p95_idx = min(count - 1, int(0.95 * count)) if count else 0
        p95 = latencies[p95_idx] if latencies else 0.0
        mean_ms = statistics.mean(latencies) if latencies else 0.0
        throughput_rps = (count / (wall_ms / 1000.0)) if wall_ms > 0 else 0.0

        return BatchScoreResponse(
            results=list(results),
            summary=BatchSummary(
                count=count,
                pass_count=pass_count,
                pass_rate=round(pass_count / count, 4) if count else 0.0,
                cache_hits=cache_hits,
                divergences=divergences,
                total_wall_ms=round(wall_ms, 3),
                mean_ms=round(mean_ms, 3),
                p50_ms=round(p50, 3),
                p95_ms=round(p95, 3),
                throughput_rps=round(throughput_rps, 2),
            ),
        )
