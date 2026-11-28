"""Task registry and immutable sandbox materializer for curated Bend 2 RLVR tasks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .models import TaskInfo

DEFAULT_TASKS_DIR = Path(__file__).resolve().parents[2] / "tasks"


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """Loaded task definition plus golden reference and adversarial payloads."""

    info: TaskInfo
    task_dir: Path


def _sha256_texts(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class TaskRegistry:
    """Loads human-owned SPEC.bend, LAWS.bend, HARNESS.bend, and task metadata."""

    def __init__(self, tasks_dir: Path | None = None) -> None:
        self.tasks_dir = Path(tasks_dir or DEFAULT_TASKS_DIR).resolve()
        self._tasks: dict[str, TaskRecord] = {}
        self.reload()

    def reload(self) -> None:
        self._tasks.clear()
        if not self.tasks_dir.exists():
            return
        for entry in sorted(self.tasks_dir.iterdir()):
            if not entry.is_dir():
                continue
            meta_path = entry / "task.json"
            spec_path = entry / "SPEC.bend"
            laws_path = entry / "LAWS.bend"
            harness_path = entry / "HARNESS.bend"
            if not (
                meta_path.is_file()
                and spec_path.is_file()
                and laws_path.is_file()
                and harness_path.is_file()
            ):
                continue

            meta_raw = meta_path.read_text(encoding="utf-8")
            meta = json.loads(meta_raw)
            spec_code = spec_path.read_text(encoding="utf-8")
            laws_code = laws_path.read_text(encoding="utf-8")
            harness_code = harness_path.read_text(encoding="utf-8")

            task_hash = _sha256_texts(meta_raw, spec_code, laws_code, harness_code)
            prompt = meta.get("prompt") or self._default_prompt(
                meta["title"], meta["description"], spec_code, laws_code
            )

            info = TaskInfo(
                id=meta["id"],
                title=meta["title"],
                category=meta["category"],
                difficulty=meta["difficulty"],
                description=meta["description"],
                task_hash=task_hash,
                spec_code=spec_code,
                laws_code=laws_code,
                harness_code=harness_code,
                prompt=prompt,
                required_symbols=list(meta.get("required_symbols", [])),
                expected_outputs=list(meta.get("expected_outputs", [])),
            )
            self._tasks[info.id] = TaskRecord(info=info, task_dir=entry)

    @staticmethod
    def _default_prompt(
        title: str, description: str, spec_code: str, laws_code: str
    ) -> str:
        return (
            f"# Task: {title}\n"
            f"{description}\n\n"
            "Write Bend 2 implementations in `main.bend` and complete formal proofs in "
            "`PROOF.bend` (importing `./SPEC.bend as Spec`, `./main.bend as Main`, and "
            "`./LAWS.bend as Laws`). Do not use `@unsafe`, `?TODO`, or foreign code.\n\n"
            "## SPEC.bend (immutable)\n```bend\n"
            f"{spec_code.strip()}\n```\n\n"
            "## LAWS.bend (immutable)\n```bend\n"
            f"{laws_code.strip()}\n```\n"
        )

    def list_tasks(self) -> list[TaskInfo]:
        return [rec.info for rec in self._tasks.values()]

    def get_task(self, task_id: str) -> TaskRecord:
        if task_id not in self._tasks:
            raise KeyError(f"Unknown task_id: {task_id}")
        return self._tasks[task_id]

    @staticmethod
    def materialize_sandbox(
        record: TaskRecord, main_code: str, proof_code: str, sandbox_dir: Path
    ) -> None:
        """Write immutable human-owned spec/laws/harness + rollout candidate files."""
        (sandbox_dir / "SPEC.bend").write_text(record.info.spec_code, encoding="utf-8")
        (sandbox_dir / "LAWS.bend").write_text(record.info.laws_code, encoding="utf-8")
        (sandbox_dir / "HARNESS.bend").write_text(
            record.info.harness_code, encoding="utf-8"
        )
        (sandbox_dir / "main.bend").write_text(main_code, encoding="utf-8")
        (sandbox_dir / "PROOF.bend").write_text(proof_code, encoding="utf-8")
