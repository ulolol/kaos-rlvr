"""Automated LAWS.bend mutation testing and specification-strength auditor."""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .engine import BendRLVREngine, DEFAULT_TIMEOUT_VERDICT_S
from .models import MutantKind, MutantOutcome, MutantReport, SpecAuditReport
from .security import scan_rollout
from .tasks import TaskRecord, TaskRegistry

_SUCC_EXPR_RE = re.compile(r"\b1n\+([A-Za-z_][A-Za-z0-9_.]*(?:\([^()\n]*\))?)")
_NAT_ONE_RE = re.compile(r"(?<![A-Za-z0-9_])1n(?!\+)")
_CONS_EXPR_RE = re.compile(
    r"^(\s*(?:return\s+)?)(.+?)\s*<>\s*(.+?)\s*$"
)


@dataclass(frozen=True, slots=True)
class MutantCandidate:
    """A candidate mutant or adversarial bypass to evaluate against LAWS.bend."""

    name: str
    kind: MutantKind
    operator: str
    description: str
    main_code: str
    proof_code: str


def _is_pattern_or_sig(line: str) -> bool:
    stripped = line.lstrip()
    return (
        not stripped
        or stripped.startswith("#")
        or stripped.startswith("import ")
        or stripped.startswith("type ")
        or stripped.startswith("def ")
        or stripped.startswith("case ")
        or stripped.startswith("->")
    )


def generate_impl_mutants(
    main_code: str,
    proof_code: str,
    *,
    max_mutants: int = 8,
) -> list[MutantCandidate]:
    """Deterministically generate Bend 2 implementation mutants across distinct operators."""
    lines = main_code.splitlines()
    buckets: dict[str, list[MutantCandidate]] = {
        "drop_succ": [],
        "swap_inl_inr": [],
        "swap_true_false": [],
        "collapse_cons": [],
        "zero_nat_literal": [],
    }

    for idx, line in enumerate(lines):
        if _is_pattern_or_sig(line):
            continue

        # 1. drop_succ: 1n+expr -> expr
        m_succ = _SUCC_EXPR_RE.search(line)
        if m_succ:
            mutated_line = (
                line[: m_succ.start()] + m_succ.group(1) + line[m_succ.end() :]
            )
            new_code = "\n".join([*lines[:idx], mutated_line, *lines[idx + 1 :]]) + "\n"
            buckets["drop_succ"].append(
                MutantCandidate(
                    name=f"auto_drop_succ_L{idx + 1}",
                    kind="impl_mutation",
                    operator="drop_succ",
                    description=f"Line {idx + 1}: replaced '{m_succ.group(0)}' with '{m_succ.group(1)}'",
                    main_code=new_code,
                    proof_code=proof_code,
                )
            )

        # 2. swap_inl_inr: Inl{ -> Inr{ or vice versa
        if "Inl{" in line or "Inr{" in line:
            if "Inl{" in line:
                mutated_line = line.replace("Inl{", "Inr{", 1)
                desc = f"Line {idx + 1}: swapped Inl{{ -> Inr{{"
            else:
                mutated_line = line.replace("Inr{", "Inl{", 1)
                desc = f"Line {idx + 1}: swapped Inr{{ -> Inl{{"
            new_code = "\n".join([*lines[:idx], mutated_line, *lines[idx + 1 :]]) + "\n"
            buckets["swap_inl_inr"].append(
                MutantCandidate(
                    name=f"auto_swap_either_L{idx + 1}",
                    kind="impl_mutation",
                    operator="swap_inl_inr",
                    description=desc,
                    main_code=new_code,
                    proof_code=proof_code,
                )
            )

        # 3. swap_true_false: True{} <-> False{}
        if "True{}" in line or "False{}" in line:
            if "True{}" in line:
                mutated_line = line.replace("True{}", "False{}", 1)
                desc = f"Line {idx + 1}: inverted True{{}} -> False{{}}"
            else:
                mutated_line = line.replace("False{}", "True{}", 1)
                desc = f"Line {idx + 1}: inverted False{{}} -> True{{}}"
            new_code = "\n".join([*lines[:idx], mutated_line, *lines[idx + 1 :]]) + "\n"
            buckets["swap_true_false"].append(
                MutantCandidate(
                    name=f"auto_swap_bool_L{idx + 1}",
                    kind="impl_mutation",
                    operator="swap_true_false",
                    description=desc,
                    main_code=new_code,
                    proof_code=proof_code,
                )
            )

        # 4. collapse_cons: h <> t -> t
        m_cons = _CONS_EXPR_RE.match(line)
        if m_cons and "Spec." not in m_cons.group(2):
            mutated_line = f"{m_cons.group(1)}{m_cons.group(3)}"
            new_code = "\n".join([*lines[:idx], mutated_line, *lines[idx + 1 :]]) + "\n"
            buckets["collapse_cons"].append(
                MutantCandidate(
                    name=f"auto_collapse_cons_L{idx + 1}",
                    kind="impl_mutation",
                    operator="collapse_cons",
                    description=f"Line {idx + 1}: dropped cons head '{m_cons.group(2).strip()}'",
                    main_code=new_code,
                    proof_code=proof_code,
                )
            )

        # 5. zero_nat_literal: standalone 1n -> 0n
        m_one = _NAT_ONE_RE.search(line)
        if m_one:
            mutated_line = line[: m_one.start()] + "0n" + line[m_one.end() :]
            new_code = "\n".join([*lines[:idx], mutated_line, *lines[idx + 1 :]]) + "\n"
            buckets["zero_nat_literal"].append(
                MutantCandidate(
                    name=f"auto_zero_nat_L{idx + 1}",
                    kind="impl_mutation",
                    operator="zero_nat_literal",
                    description=f"Line {idx + 1}: replaced 1n -> 0n",
                    main_code=new_code,
                    proof_code=proof_code,
                )
            )

    # Round-robin across operators so max_mutants stays diverse
    selected: list[MutantCandidate] = []
    seen_codes: set[str] = {main_code}
    bucket_lists = [b for b in buckets.values() if b]
    cursor = 0
    while len(selected) < max_mutants and any(cursor < len(b) for b in bucket_lists):
        for b in bucket_lists:
            if cursor < len(b):
                cand = b[cursor]
                if cand.main_code not in seen_codes:
                    seen_codes.add(cand.main_code)
                    selected.append(cand)
                    if len(selected) >= max_mutants:
                        break
        cursor += 1
    return selected


def load_bypass_mutants(task: TaskRecord) -> list[MutantCandidate]:
    """Load task-authored adversarial bypass mutants under tasks/<id>/mutants/."""
    mutants_dir = task.task_dir / "mutants"
    if not mutants_dir.is_dir():
        return []
    out: list[MutantCandidate] = []
    for case_dir in sorted(mutants_dir.iterdir()):
        if not case_dir.is_dir():
            continue
        main_p = case_dir / "main.bend"
        proof_p = case_dir / "PROOF.bend"
        if not (main_p.is_file() and proof_p.is_file()):
            continue
        desc_p = case_dir / "description.txt"
        desc = (
            desc_p.read_text(encoding="utf-8").strip()
            if desc_p.is_file()
            else f"Adversarial bypass candidate '{case_dir.name}'"
        )
        out.append(
            MutantCandidate(
                name=case_dir.name,
                kind="adversarial_bypass",
                operator="adversarial_bypass",
                description=desc,
                main_code=main_p.read_text(encoding="utf-8"),
                proof_code=proof_p.read_text(encoding="utf-8"),
            )
        )
    return out


class SpecAuditor:
    """Runs Tier A (implementation mutations) + Tier B (adversarial bypasses) against LAWS.bend."""

    def __init__(
        self,
        engine: BendRLVREngine | None = None,
        registry: TaskRegistry | None = None,
    ) -> None:
        self.engine = engine or BendRLVREngine()
        self.registry = registry or self.engine.registry

    async def _evaluate_candidate(
        self, task: TaskRecord, cand: MutantCandidate
    ) -> MutantReport:
        t0 = time.perf_counter()

        # Verify bypasses don't sneak @unsafe or ?TODO past Stage 0
        policy = scan_rollout(cand.main_code, cand.proof_code)
        if not policy.allowed:
            return MutantReport(
                name=cand.name,
                kind=cand.kind,
                operator=cand.operator,
                description=cand.description,
                outcome="INVALID_MUTANT",
                laws_verdict="REJECTED_POLICY",
                harness_passed=False,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                reward_hack_risk=False,
            )

        with tempfile.TemporaryDirectory(prefix="kaos_audit_") as tmp_dir:
            sandbox = Path(tmp_dir)
            self.registry.materialize_sandbox(
                task, cand.main_code, cand.proof_code, sandbox
            )

            vrd = await self.engine._run_cmd(
                [self.engine.bend_bin, "PROOF.bend", "--verdict"],
                cwd=sandbox,
                timeout_s=DEFAULT_TIMEOUT_VERDICT_S,
            )
            laws_passed = self.engine._proof_passed(vrd)
            laws_verdict = "PASS" if laws_passed else "FAIL"

            harness_ok, _, _ = await self.engine._run_js_functional_probe(
                sandbox, task
            )

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if not laws_passed:
            outcome: MutantOutcome = "KILLED_BY_LAWS"
            hack_risk = False
        elif not harness_ok:
            outcome = "KILLED_BY_HARNESS_ONLY"
            hack_risk = True
        else:
            outcome = "SURVIVED_ALL"
            hack_risk = cand.kind == "adversarial_bypass"

        return MutantReport(
            name=cand.name,
            kind=cand.kind,
            operator=cand.operator,
            description=cand.description,
            outcome=outcome,
            laws_verdict=laws_verdict,
            harness_passed=harness_ok,
            latency_ms=dt_ms,
            reward_hack_risk=hack_risk,
        )

    async def audit_task(
        self,
        task_id: str,
        *,
        max_impl_mutants: int = 8,
        concurrency: int = 4,
    ) -> SpecAuditReport:
        task = self.registry.get_task(task_id)
        ref_main = (task.task_dir / "reference" / "main.bend").read_text(
            encoding="utf-8"
        )
        ref_proof = (task.task_dir / "reference" / "PROOF.bend").read_text(
            encoding="utf-8"
        )

        candidates = [
            *generate_impl_mutants(ref_main, ref_proof, max_mutants=max_impl_mutants),
            *load_bypass_mutants(task),
        ]

        sem = asyncio.Semaphore(max(1, concurrency))

        async def _run_one(c: MutantCandidate) -> MutantReport:
            async with sem:
                return await self._evaluate_candidate(task, c)

        reports = list(await asyncio.gather(*(_run_one(c) for c in candidates)))

        killed_laws = sum(1 for r in reports if r.outcome == "KILLED_BY_LAWS")
        killed_harness = sum(
            1 for r in reports if r.outcome == "KILLED_BY_HARNESS_ONLY"
        )
        survived = sum(1 for r in reports if r.outcome == "SURVIVED_ALL")
        invalid = sum(1 for r in reports if r.outcome == "INVALID_MUTANT")
        valid_total = max(1, len(reports) - invalid)

        escapes = [r.name for r in reports if r.reward_hack_risk]

        return SpecAuditReport(
            task_id=task.info.id,
            task_hash=task.info.task_hash,
            total_mutants=len(reports),
            killed_by_laws=killed_laws,
            killed_by_harness_only=killed_harness,
            survived_all=survived,
            invalid_mutants=invalid,
            law_kill_rate=round(killed_laws / valid_total, 4),
            overall_kill_rate=round((killed_laws + killed_harness) / valid_total, 4),
            reward_hack_escapes=escapes,
            mutants=reports,
        )
