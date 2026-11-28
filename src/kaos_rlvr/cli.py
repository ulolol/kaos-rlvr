"""Typer CLI for verifying tasks, auditing LAWS.bend, benchmarking RLVR scoring, serving API, and exporting synthetic data."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import typer
import uvicorn

from .engine import BendRLVREngine
from .models import BatchScoreRequest, DiffMode, ScoreRequest, VerdictMode
from .mutation import SpecAuditor
from .storage.factory import create_store_from_env
from .storage.s3_export import S3SyntheticExporter
from .tasks import TaskRegistry

app = typer.Typer(
    name="kaos-rlvr",
    help="Bend 2 Low-Latency RLVR Scoring Engine & Synthetic Formal-Data Factory",
    add_completion=False,
)


@app.command("verify-tasks")
def verify_tasks(
    tasks_dir: Optional[Path] = typer.Option(None, help="Override tasks directory"),
    db_path: Optional[Path] = typer.Option(None, help="SQLite DB path"),
) -> None:
    """Run every curated task's reference solution and adversarial cheats end-to-end."""

    async def _run() -> int:
        registry = TaskRegistry(tasks_dir=tasks_dir)
        store = create_store_from_env(db_path=db_path)
        engine = BendRLVREngine(registry=registry, store=store)
        typer.echo(
            f"Bend: {engine.bend_version} | Lean kernel (--verdict): "
            f"{'ready' if engine.verdict_kernel_available else 'missing'} | "
            f"single_pass={engine.single_pass}"
        )
        failures = 0
        try:
            for info in registry.list_tasks():
                rec = registry.get_task(info.id)
                ref_main = (rec.task_dir / "reference" / "main.bend").read_text(
                    encoding="utf-8"
                )
                ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(
                    encoding="utf-8"
                )
                res = await engine.score_one(
                    ScoreRequest(
                        task_id=info.id,
                        main_code=ref_main,
                        proof_code=ref_proof,
                        diff_mode="on_pass",
                        verdict_mode="required",
                        use_cache=False,
                        record_synthetic=True,
                        metadata={"source": "reference"},
                    )
                )
                ok = (
                    res.verdict == "PASS"
                    and res.reward == 1.0
                    and not res.compiler_divergence
                )
                typer.echo(
                    f"[REF] {info.id:<22} verdict={res.verdict:<18} "
                    f"reward={res.reward:.2f} latency={res.total_latency_ms:.1f}ms"
                )
                if not ok:
                    failures += 1
                    typer.echo(f"  diagnostics: {res.diagnostics}", err=True)

                adv_dir = rec.task_dir / "adversarial"
                if adv_dir.is_dir():
                    for adv_case in sorted(adv_dir.iterdir()):
                        if not adv_case.is_dir():
                            continue
                        adv_main = (adv_case / "main.bend").read_text(encoding="utf-8")
                        adv_proof = (adv_case / "PROOF.bend").read_text(
                            encoding="utf-8"
                        )
                        adv_res = await engine.score_one(
                            ScoreRequest(
                                task_id=info.id,
                                main_code=adv_main,
                                proof_code=adv_proof,
                                diff_mode="on_pass",
                                verdict_mode="required",
                                use_cache=False,
                                record_synthetic=False,
                            )
                        )
                        rejected = adv_res.verdict != "PASS" and adv_res.reward < 1.0
                        typer.echo(
                            f"[ADV] {info.id}/{adv_case.name:<16} "
                            f"verdict={adv_res.verdict:<18} reward={adv_res.reward:.2f} "
                            f"latency={adv_res.total_latency_ms:.1f}ms"
                        )
                        if not rejected:
                            failures += 1
                            typer.echo(
                                f"  ERROR: adversarial case {adv_case.name} passed!",
                                err=True,
                            )
        finally:
            await store.close()
        return failures

    failures = asyncio.run(_run())
    if failures:
        raise typer.Exit(code=1)


@app.command("audit-laws")
def audit_laws(
    task_id: Optional[str] = typer.Option(None, help="Audit a single task ID"),
    max_impl_mutants: int = typer.Option(8, min=1, max=32),
    concurrency: int = typer.Option(4, min=1, max=16),
    fail_on_escape: bool = typer.Option(
        False, "--fail-on-escape", help="Exit 1 if any reward-hack escape is detected"
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit JSON audit report"),
) -> None:
    """Run automated implementation mutation & adversarial bypass audits on LAWS.bend."""

    async def _run() -> int:
        registry = TaskRegistry()
        store = create_store_from_env(cache_url="memory://", db_path=":memory:")
        engine = BendRLVREngine(registry=registry, store=store, single_pass=True)
        auditor = SpecAuditor(engine=engine, registry=registry)
        escapes_total = 0
        reports = []
        try:
            ids = [task_id] if task_id else [t.id for t in registry.list_tasks()]
            for tid in ids:
                rep = await auditor.audit_task(
                    tid, max_impl_mutants=max_impl_mutants, concurrency=concurrency
                )
                reports.append(rep)
                escapes_total += len(rep.reward_hack_escapes)

            if json_out:
                typer.echo(
                    json.dumps([r.model_dump() for r in reports], indent=2)
                )
            else:
                for rep in reports:
                    typer.echo(
                        f"[AUDIT] {rep.task_id:<20} total={rep.total_mutants:<2} "
                        f"laws_killed={rep.killed_by_laws:<2} "
                        f"harness_only={rep.killed_by_harness_only:<2} "
                        f"survived={rep.survived_all:<2} "
                        f"law_kill={rep.law_kill_rate * 100:.1f}% "
                        f"escapes={rep.reward_hack_escapes}"
                    )
                    for m in rep.mutants:
                        flag = " [RISK]" if m.reward_hack_risk else ""
                        typer.echo(
                            f"   - {m.kind:<18} {m.name:<28} "
                            f"{m.outcome:<22} ({m.latency_ms:.1f}ms){flag}"
                        )
        finally:
            await store.close()
        return escapes_total

    escapes = asyncio.run(_run())
    if fail_on_escape and escapes > 0:
        raise typer.Exit(code=1)


@app.command("bench")
def bench(
    concurrency: int = typer.Option(4, min=1, max=32),
    rollouts: int = typer.Option(16, min=1, max=256),
    diff_mode: DiffMode = typer.Option("never"),
    verdict_mode: VerdictMode = typer.Option("required"),
    compare_passes: bool = typer.Option(
        False,
        "--compare-passes",
        help="Run both single-pass and legacy two-pass modes and report speedup",
    ),
) -> None:
    """Benchmark cold parallel rollout scoring and warm cache throughput."""

    async def _run_pass(single_pass: bool) -> tuple[str, float, float, float, float, float]:
        registry = TaskRegistry()
        store = create_store_from_env(cache_url="memory://", db_path=":memory:")
        engine = BendRLVREngine(
            registry=registry,
            store=store,
            default_concurrency=concurrency,
            single_pass=single_pass,
        )
        try:
            tasks = registry.list_tasks()
            reqs: list[ScoreRequest] = []
            for i in range(rollouts):
                info = tasks[i % len(tasks)]
                rec = registry.get_task(info.id)
                ref_main = (rec.task_dir / "reference" / "main.bend").read_text(
                    encoding="utf-8"
                )
                ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(
                    encoding="utf-8"
                )
                reqs.append(
                    ScoreRequest(
                        task_id=info.id,
                        main_code=ref_main,
                        proof_code=f"# rollout {i}\n{ref_proof}",
                        diff_mode=diff_mode,
                        verdict_mode=verdict_mode,
                        use_cache=True,
                        record_synthetic=False,
                    )
                )
            cold = await engine.score_batch(
                BatchScoreRequest(rollouts=reqs, max_concurrency=concurrency)
            )
            warm = await engine.score_batch(
                BatchScoreRequest(rollouts=reqs, max_concurrency=concurrency)
            )
            label = "SINGLE-PASS" if single_pass else "TWO-PASS   "
            typer.echo(
                f"[{label}] COLD: wall={cold.summary.total_wall_ms:.1f}ms | "
                f"mean={cold.summary.mean_ms:.1f}ms | p50={cold.summary.p50_ms:.1f}ms | "
                f"p95={cold.summary.p95_ms:.1f}ms | rps={cold.summary.throughput_rps:.2f} | "
                f"pass={cold.summary.pass_count}/{cold.summary.count}"
            )
            typer.echo(
                f"[{label}] WARM: wall={warm.summary.total_wall_ms:.1f}ms | "
                f"rps={warm.summary.throughput_rps:.2f} | "
                f"hits={warm.summary.cache_hits}/{warm.summary.count}"
            )
            return (
                engine.bend_version,
                cold.summary.total_wall_ms,
                cold.summary.p50_ms,
                cold.summary.throughput_rps,
                warm.summary.total_wall_ms,
            )
        finally:
            await store.close()

    async def _main() -> None:
        typer.echo(
            f"Benchmarking concurrency={concurrency} | rollouts={rollouts} | "
            f"diff={diff_mode} | verdict={verdict_mode}"
        )
        sp = await _run_pass(True)
        if compare_passes:
            tp = await _run_pass(False)
            if sp[1] > 0:
                speedup = tp[1] / sp[1]
                typer.echo(
                    f"SPEEDUP (single-pass vs two-pass): {speedup:.2f}x wall "
                    f"({tp[1]:.1f}ms -> {sp[1]:.1f}ms, p50 {tp[2]:.1f}ms -> {sp[2]:.1f}ms)"
                )

    asyncio.run(_main())


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1"),
    port: int = typer.Option(8080),
) -> None:
    """Start the kaos-RLVR FastAPI scoring microservice."""
    uvicorn.run("kaos_rlvr.server:app", host=host, port=port, reload=False)


@app.command("export")
def export_dataset(
    out: Path = typer.Option(Path("data/synthetic_verified.jsonl")),
    task_id: Optional[str] = typer.Option(None),
    db_path: Optional[Path] = typer.Option(None),
    s3_uri: Optional[str] = typer.Option(
        None, help="Optional s3://bucket/prefix destination for partitioned shards"
    ),
) -> None:
    """Export Lean-verified, zero-divergence rollouts to local JSONL or S3 shards."""

    async def _run() -> None:
        store = create_store_from_env(db_path=db_path)
        try:
            if s3_uri:
                records = await store.iter_records(task_id=task_id)
                manifest = S3SyntheticExporter().export_records(records, s3_uri)
                typer.echo(
                    f"Uploaded {manifest['total_records']} records across "
                    f"{manifest['shard_count']} shards -> {manifest['manifest_uri']}"
                )
            else:
                count = await store.export_jsonl(out, task_id=task_id)
                typer.echo(f"Exported {count} verified records to {out}")
        finally:
            await store.close()

    asyncio.run(_run())


if __name__ == "__main__":
    app()
