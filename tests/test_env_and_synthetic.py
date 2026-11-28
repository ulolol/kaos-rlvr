"""Tests for BendRLVREnv and SQLite synthetic formal-data factory."""

from __future__ import annotations

import json
from pathlib import Path

from kaos_rlvr.env import BendRLVREnv


def test_env_sync_and_synthetic_deduplication(tmp_path: Path) -> None:
    db_path = tmp_path / "rlvr.db"
    export_path = tmp_path / "out.jsonl"

    with BendRLVREnv(db_path=db_path, diff_mode="never", verdict_mode="required") as env:
        prompt = env.get_prompt("sm_token_ledger")
        assert "step_conserves" in prompt

        rec = env.registry.get_task("sm_token_ledger")
        ref_main = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
        ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8")
        bad_proof = (rec.task_dir / "adversarial" / "cheat_unsafe" / "PROOF.bend").read_text(
            encoding="utf-8"
        )

        batch = env.score_batch(
            [
                ("sm_token_ledger", ref_main, ref_proof),
                ("sm_token_ledger", ref_main, ref_proof),  # duplicate proof_hash
                ("sm_token_ledger", ref_main, bad_proof),  # policy cheat must not enter synthetic DB
            ]
        )
        assert batch.summary.count == 3
        assert batch.summary.pass_count == 2
        assert batch.results[2].verdict == "REJECTED_POLICY"

        exported = env.export_synthetic_jsonl(export_path)
        assert exported == 1
        rows = [json.loads(ln) for ln in export_path.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 1
        assert rows[0]["task_id"] == "sm_token_ledger"
        assert rows[0]["verdict"] == "PASS"
