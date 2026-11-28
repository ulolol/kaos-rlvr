"""FastAPI microservice tests for kaos-RLVR."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from kaos_rlvr.server import create_app
from kaos_rlvr.tasks import TaskRegistry


def test_server_endpoints_audit_and_synthetic_export() -> None:
    app = create_app(cache_url="memory://", db_path=":memory:")
    registry = TaskRegistry()
    rec = registry.get_task("codec_rle_nat")
    ref_main = (rec.task_dir / "reference" / "main.bend").read_text(encoding="utf-8")
    ref_proof = (rec.task_dir / "reference" / "PROOF.bend").read_text(encoding="utf-8")

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        h_data = health.json()
        assert h_data["status"] == "ok"
        assert h_data["tasks_loaded"] == 4
        assert h_data["verdict_kernel_available"] is True
        assert h_data["single_pass"] is True
        assert h_data["cache_backend"] == "memory"
        assert h_data["synthetic_backend"] == "sqlite"
        assert h_data["storage_health"] == {"cache": True, "synthetic": True}

        tasks_resp = client.get("/v1/tasks")
        assert tasks_resp.status_code == 200
        task_ids = {t["id"] for t in tasks_resp.json()}
        assert task_ids == {
            "alg_nat_arith",
            "alg_insertion_sort",
            "sm_token_ledger",
            "codec_rle_nat",
        }

        missing = client.get("/v1/tasks/nonexistent")
        assert missing.status_code == 404

        audit_resp = client.get("/v1/tasks/sm_token_ledger/audit?max_impl_mutants=2")
        assert audit_resp.status_code == 200
        audit_data = audit_resp.json()
        assert audit_data["task_id"] == "sm_token_ledger"
        assert audit_data["reward_hack_escapes"] == []
        assert audit_data["law_kill_rate"] == 1.0

        score_resp = client.post(
            "/v1/score",
            json={
                "task_id": "codec_rle_nat",
                "main_code": ref_main,
                "proof_code": ref_proof,
                "diff_mode": "on_pass",
                "verdict_mode": "required",
            },
        )
        assert score_resp.status_code == 200
        s_data = score_resp.json()
        assert s_data["verdict"] == "PASS"
        assert s_data["reward"] == 1.0

        batch_resp = client.post(
            "/v1/score/batch",
            json={
                "rollouts": [
                    {
                        "task_id": "codec_rle_nat",
                        "main_code": ref_main,
                        "proof_code": ref_proof,
                        "diff_mode": "on_pass",
                    }
                ]
            },
        )
        assert batch_resp.status_code == 200
        b_data = batch_resp.json()
        assert b_data["summary"]["cache_hits"] == 1
        assert b_data["summary"]["pass_count"] == 1

        stats = client.get("/v1/synthetic/stats")
        assert stats.status_code == 200
        assert stats.json()["total_records"] == 1

        export = client.get("/v1/synthetic/export")
        assert export.status_code == 200
        lines = [ln for ln in export.text.splitlines() if ln.strip()]
        assert len(lines) == 1
        parsed = json.loads(lines[0])
        assert parsed["task_id"] == "codec_rle_nat"
        assert parsed["diff_verified"] is True
