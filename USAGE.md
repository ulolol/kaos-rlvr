# Usage Guide (`kaos-RLVR`)

This guide covers installation, CLI commands, HTTP microservice endpoints, Python RLVR training loop integration (`BendRLVREnv`), distributed Redis/PostgreSQL/S3 configuration, and authoring/auditing new Bend 2 vericoding tasks.

---

## 1. Prerequisites & Environment Setup

### System Binaries
`kaos-RLVR` invokes the Bend 2 toolchain, Clang (for Native differential checks), Node.js (for JS differential checks), and Lean `v4.34.0` (for `--verdict` kernel checking):

```bash
# 1. Bend 2 (>= 2.0.40)
curl -fsSL https://bend-lang.com/install.sh | sh

# 2. Lean v4.34.0 via elan (required by `bend --verdict`)
curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | \
  sh -s -- -y --no-modify-path --default-toolchain leanprover/lean4:v4.34.0

# 3. Export PATH and disable Bend daily update ping
export PATH="$HOME/.bend/bin:$HOME/.elan/bin:$PATH"
export BEND_NO_TELEMETRY=1

# 4. Verify binaries
bend version
lean --version
clang --version
node --version
```

> **First-run note:** The very first `bend ... --verdict` invocation compiles `~/.bend/bend2/bendtt.lean` into a native kernel binary at `~/.bend/bendtt/<hash>/bendtt` (~24s one-time on Apple M1 Pro). All subsequent `--verdict` runs use the cached binary (~94 ms). In container builds, warm the kernel once during `docker build` or set `BENDTT=/path/to/prebuilt/bendtt`.

### Python Environment
```bash
# Local SQLite/Memory only:
uv sync --python 3.13 --extra dev

# With distributed Redis, PostgreSQL, and S3 support:
uv sync --python 3.13 --extra dev --extra distributed
```

---

## 2. Environment Variables

| Variable | Description | Default |
|---|---|---|
| `KAOS_RLVR_BEND_BIN` | Path override for `bend` executable | `bend` on `PATH` or `~/.bend/bin/bend` |
| `KAOS_RLVR_NODE_BIN` | Path override for `node` executable | `node` on `PATH` |
| `KAOS_RLVR_TASKS_DIR` | Directory containing task subdirectories | `./tasks` |
| `KAOS_RLVR_DB` | Local SQLite DB path (or `:memory:`) | `./data/kaos_rlvr.db` |
| `KAOS_RLVR_CACHE_URL` | Cache backend URI: `memory://`, `sqlite:///path.db`, `redis://host:6379/0`, `rediss://...` | Uses `KAOS_RLVR_DB` |
| `KAOS_RLVR_CACHE_TTL_S` | Redis cache entry TTL in seconds | `86400` |
| `KAOS_RLVR_SYNTHETIC_URL` | Durable synthetic store URI: `sqlite:///path.db`, `postgresql://user:pass@host:5432/db` | Uses `KAOS_RLVR_DB` |
| `KAOS_RLVR_SINGLE_PASS` | `1` for single-pass `--verdict` (recommended), `0` for legacy two-pass | `1` |
| `KAOS_RLVR_S3_ENDPOINT_URL` | Custom S3-compatible endpoint (MinIO, Cloudflare R2, LocalStack) | Unset (AWS S3) |
| `BEND_NO_TELEMETRY` | Set to `1` to disable Bend update checks (automatically set in subprocesses) | `1` |
| `BENDTT` | Optional path to a prebuilt BendTT Lean kernel executable | Auto-detected under `~/.bend/bendtt/` |

---

## 3. CLI Reference (`kaos-rlvr`)

### Verify All Curated Tasks & Adversarial Cheats
Runs every task's golden `reference/` solution (`PASS`, `reward=1.00`) and all `adversarial/` cheat payloads (`REJECTED_POLICY` / `FAIL`):
```bash
uv run kaos-rlvr verify-tasks
```

### Audit `LAWS.bend` Specifications Against Mutations & Bypasses
Runs Tier A automated implementation mutations (`drop_succ`, `swap_inl_inr`, `swap_true_false`, `collapse_cons`, `zero_nat_literal`) and Tier B adversarial bypasses (`tasks/<id>/mutants/`):
```bash
# Audit all tasks and fail CI if any reward-hack escape is found
uv run kaos-rlvr audit-laws --fail-on-escape

# Audit a single task with JSON output
uv run kaos-rlvr audit-laws --task-id sm_token_ledger --json
```

### Benchmark Parallel Throughput & Single-Pass Speedup
```bash
# Inner-loop RLVR speed (Static + Lean --verdict, no clang diff)
uv run kaos-rlvr bench --concurrency 4 --rollouts 16 --diff-mode never --compare-passes

# Full assurance gate (Static + Lean --verdict + parallel Native/JS diff)
uv run kaos-rlvr bench --concurrency 4 --rollouts 8 --diff-mode on_pass --compare-passes
```

### Start the HTTP Microservice
```bash
uv run kaos-rlvr serve --host 0.0.0.0 --port 8080
```

### Export Verified Synthetic Formal Dataset
```bash
# Export to local JSONL
uv run kaos-rlvr export --out data/synthetic_verified.jsonl

# Filter by task
uv run kaos-rlvr export --task-id codec_rle_nat --out data/rle.jsonl

# Upload partitioned JSONL shards + SHA-256 manifest to S3 / MinIO / R2
uv run kaos-rlvr export --s3-uri s3://my-rlvr-bucket/bend2/v1
```

---

## 4. HTTP Microservice API

### `GET /health`
Returns Bend version, Lean kernel status, `single_pass` setting, active storage backends, and live backend ping health:
```bash
curl -s http://127.0.0.1:8080/health | jq
```

### `GET /v1/tasks` & `GET /v1/tasks/{task_id}`
Lists task metadata, immutable `task_hash`, `SPEC.bend`, `LAWS.bend`, `HARNESS.bend`, and ready-to-send LLM `prompt`:
```bash
curl -s http://127.0.0.1:8080/v1/tasks/alg_nat_arith | jq '{id, task_hash, required_symbols}'
```

### `GET /v1/tasks/{task_id}/audit`
Runs the live `SpecAuditor` on a task and returns `law_kill_rate`, `overall_kill_rate`, `reward_hack_escapes`, and per-mutant verdicts:
```bash
curl -s "http://127.0.0.1:8080/v1/tasks/sm_token_ledger/audit?max_impl_mutants=8" | jq
```

### `POST /v1/score`
Scores a single `(task_id, main_code, proof_code)` rollout:
```bash
curl -s -X POST http://127.0.0.1:8080/v1/score \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "alg_nat_arith",
    "main_code": "import Base\nimport ./SPEC.bend as Spec\n...",
    "proof_code": "import Base\nimport ./SPEC.bend as Spec\nimport ./main.bend as Main\nimport ./LAWS.bend as Laws\n...",
    "reward_mode": "tiered_verifiable",
    "diff_mode": "on_pass",
    "verdict_mode": "required",
    "use_cache": true,
    "record_synthetic": true
  }' | jq
```

**Tuning options:**
- `reward_mode`:
  - `"tiered_verifiable"` (default): `0.0` policy reject / broken `main.bend`; `0.15` `main.bend` type-checks; `0.35` JS harness matches oracle; `0.50` TS proof passes but Lean kernel mismatches; `0.80` `--verdict` passes but harness mismatches; `1.0` full `PASS`. `1.0` implies Lean verification only with `verdict_mode="required"` (or `"auto"` with an available kernel); `BendTT infrastructure` errors are `0.0`, not `0.50`, and are not cached.
  - `"strict_binary"`: `1.0` on full `PASS`, `0.0` otherwise.
- `diff_mode`:
  - `"never"`: Fastest inner-loop RLVR mode (~207 ms p50 cold on M1 Pro; skips `clang` + Node differential test).
  - `"on_pass"` (default): Runs parallel Native C vs. Node.js differential test only when `--verdict` passes, and flags `COMPILER_DIVERGENCE` (`reward=0.0`) if Native and JS disagree.
  - `"always"`: Runs the differential check whenever proofs pass (currently equivalent to `"on_pass"`; Stage 3 is only reached after all proof gates succeed).
- `verdict_mode`: `"required"` (default), `"auto"`, or `"skip"`.
  - `"required"`: always run the Lean `BendTT` kernel; `PASS`/`reward=1.0` requires `--verdict`. If the kernel is unavailable, `FAIL` (`BendTT infrastructure`, not cached).
  - `"auto"`: run the Lean kernel only if `verdict_kernel_available`; otherwise fall back to TypeScript `--check-only` + Stage 3. `PASS`/`reward=1.0` does **not** imply Lean verification in this mode; synthetic recording still requires `run_verdict`. The `run_verdict` flag is part of the cache key.
  - `"skip"`: never invoke Lean; `PASS`/`reward=1.0` is TypeScript `--check-only` + Stage 3 only. Synthetic recording is disabled (`run_verdict=false`).

### `POST /v1/score/batch`
Scores up to 512 rollouts concurrently with bounded semaphore parallelism:
```bash
curl -s -X POST http://127.0.0.1:8080/v1/score/batch \
  -H "Content-Type: application/json" \
  -d '{
    "max_concurrency": 8,
    "rollouts": [
      {"task_id": "alg_nat_arith", "main_code": "...", "proof_code": "...", "diff_mode": "never"},
      {"task_id": "alg_nat_arith", "main_code": "...", "proof_code": "...", "diff_mode": "never"}
    ]
  }' | jq '.summary'
```

### `GET /v1/synthetic/stats` & `GET /v1/synthetic/export`
Inspect counts and stream NDJSON of deduplicated, `--verdict`-verified rollouts:
```bash
curl -s http://127.0.0.1:8080/v1/synthetic/stats | jq
curl -s "http://127.0.0.1:8080/v1/synthetic/export?task_id=codec_rle_nat" > codec_rle.jsonl
```

---

## 5. Python RLVR Training Loop Integration (`BendRLVREnv`)

Use `BendRLVREnv` directly inside GRPO / PPO / TRL / verl reward callbacks without HTTP overhead:

```python
from kaos_rlvr import BendRLVREnv

with BendRLVREnv(
    reward_mode="tiered_verifiable",
    diff_mode="never",       # fast inner-loop reward (~207 ms p50 cold, <1 ms cache hit)
    verdict_mode="required", # still enforces Lean BendTT kernel
    max_concurrency=8,
) as env:
    prompts = {t.id: env.get_prompt(t.id) for t in env.list_tasks()}

    # Given G rollouts from your policy for a batch of prompts:
    batch_res = env.score_batch([
        ("sm_token_ledger", main_1, proof_1),
        ("sm_token_ledger", main_2, proof_2),
    ])
    rewards = [r.reward for r in batch_res.results]
    pass_rate = batch_res.summary.pass_rate

    # Periodically re-score winning rollouts with diff_mode="on_pass" before SFT export
    env.export_synthetic_jsonl("data/grpo_verified.jsonl")
```

For async frameworks (`asyncio`), use `await env.score_async(...)` and `await env.score_batch_async(...)`.

---

## 6. Distributed Deployment (Redis + PostgreSQL + S3)

Point stateless `kaos-rlvr serve` workers behind a load balancer at shared Redis and PostgreSQL instances:

```bash
export KAOS_RLVR_CACHE_URL="redis://redis-cluster.internal:6379/0"
export KAOS_RLVR_CACHE_TTL_S=86400
export KAOS_RLVR_SYNTHETIC_URL="postgresql://rlvr:secret@pg.internal:5432/kaos_rlvr"
export KAOS_RLVR_SINGLE_PASS=1

uv run kaos-rlvr serve --host 0.0.0.0 --port 8080
```

- `RedisCacheBackend` pairs an in-process L1 LRU cache with Redis TTL storage (`{prefix}:score:{key}` and `{prefix}:diff:{main_key}`).
- `PostgresSyntheticStore` automatically creates `synthetic_dataset` and `idx_syn_task` on startup and deduplicates rollouts via `ON CONFLICT (proof_hash) DO NOTHING`.
- `S3SyntheticExporter` partitions exported records by `task_id=<id>/bend=<ver>/part-<ts>-<sha8>.jsonl` and writes a `manifest-<ts>.json` containing SHA-256 checksums.

---

## 7. Authoring & Auditing a New Task

Create a directory `tasks/<task_id>/` with:
1. `task.json`:
   ```json
   {
     "id": "my_new_task",
     "title": "My Verified Task",
     "category": "algorithms",
     "difficulty": "medium",
     "description": "Concise task specification.",
     "required_symbols": ["my_fn"],
     "expected_outputs": ["line1", "line2"]
   }
   ```
2. `SPEC.bend`: Human-owned data types and specification helpers.
3. `LAWS.bend`: Human-owned `law` declarations importing `./SPEC.bend as Spec` and `./main.bend as Main`.
4. `HARNESS.bend`: Deterministic `def main() -> IO(Unit):` test driver printing lines with `IO.print(...)` (must produce identical stdout on both `node harness.js` and compiled C `./harness_bin`).
5. `reference/main.bend` & `reference/PROOF.bend`: Verified golden implementation and proof (`PROOF.bend` must import `./LAWS.bend as Laws`).
6. `adversarial/<cheat_name>/{main.bend, PROOF.bend}`: Negative cases (`@unsafe`, `?TODO`, wrong implementation).
7. `mutants/<bypass_name>/{main.bend, PROOF.bend}`: Adversarial bypass implementations with trivial `{==}` or incomplete proofs to challenge `LAWS.bend`.

Validate the new task before committing:
```bash
uv run kaos-rlvr verify-tasks
uv run kaos-rlvr audit-laws --task-id my_new_task --fail-on-escape
```

---

## 8. Troubleshooting

- **`BendTT infrastructure: the kernel did not build`**: `lean` (`leanprover/lean4:v4.34.0`) is missing from `PATH` and `$BENDTT` is unset. Install `elan` with `leanprover/lean4:v4.34.0` or set `BENDTT` to a prebuilt `bendtt` binary.
- **Native compile slow or failing**: Ensure `clang >= 14` is installed on `PATH`. For fast inner-loop RLVR training without `clang` overhead, pass `diff_mode="never"`.
- **Stage 0 `REJECTED_POLICY` on valid-looking code**: Rollouts in `main.bend` / `PROOF.bend` cannot import external files, call `IO`/`Process`/`File`/`TCP`/`UDP`, declare `law`, use `@unsafe`, use `def f?(...)`, or leave `?TODO` / `?hole` tokens.
