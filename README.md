# kaos-RLVR

**Low-Latency RLVR Vericoding Scoring Engine, Gym Environment, and Synthetic Formal-Data Factory for Bend 2**

`kaos-RLVR` is a horizontally scalable Reinforcement Learning with Verifiable Rewards (RLVR) verification gateway, `LAWS.bend` mutation auditor, and synthetic formal-data pipeline built on **[Bend 2](https://github.com/bendlang/bend)** (`v2.0.40`), its **Lean-formalized `BendTT` kernel** (`--verdict`), and **parallel Native C vs. JavaScript differential testing**.

For step-by-step installation, CLI flags, HTTP API payloads, Python trainer integration, and task authoring, see **[USAGE.md](./USAGE.md)**.

---

## Why Bend 2 for RLVR?

Post-training coding and reasoning LLMs with RLVR bottlenecks on **verifier latency**: policy updates stall until every rollout in a batch receives a reward. Traditional theorem provers (Lean 4, Rocq) often take multi-second to multi-minute checks per rollout, while unit-test-only verifiers fail when models game or control the test oracle.

`kaos-RLVR` separates **human-owned immutable specifications (`SPEC.bend`, `LAWS.bend`, `HARNESS.bend`)** from **model-generated candidate rollouts (`main.bend`, `PROOF.bend`)** and validates every rollout through four defense-in-depth gates:

```mermaid
flowchart LR
  R["Rollout: main.bend + PROOF.bend"] --> S0["Stage 0: Static Policy Scan\n(@unsafe, ?TODO, def f?, IO, foreign imports)"]
  S0 -->|Violations| REJ["REJECTED_POLICY (0.0)"]
  S0 -->|Clean| CACHE{"Pluggable Cache\nMemory | SQLite | Redis"}
  CACHE -->|Hit| HIT["Instant Return (<1 ms)"]
  CACHE -->|Miss| S12["Single-Pass Stage 1+2:\nbend PROOF.bend --verdict\n(TS check + Lean v4.34.0 kernel)"]
  S12 -->|TS Fail| PROBE["Tiered Probe: main_check (0.15)\n+ JS Harness (0.35)"]
  S12 -->|Kernel Mismatch| MM["FAIL (0.50 tiered / 0.0 strict)"]
  S12 -->|ALL PROOFS CHECK| S3["Parallel Stage 3:\nNative C (clang) || Node.js Diff"]
  S3 -->|Native != JS| DIV["COMPILER_DIVERGENCE (0.0)"]
  S3 -->|Both == Oracle| PASS["PASS (1.0) -> SQLite / Postgres -> S3"]
```

---

## Measured Performance (Apple M1 Pro, Bend 2.0.40, Lean v4.34.0)

Benchmarked live via `kaos-rlvr bench --compare-passes` (`concurrency=4`, `verdict_mode=required`):

| Mode | Workload | Single-Pass Wall | Single-Pass p50 | Single-Pass RPS | Two-Pass Wall | Speedup |
|---|---|---:|---:|---:|---:|---:|
| **Cold (`diff_mode=never`)** | 16 rollouts (single-pass `--verdict`) | **849.2 ms** | **207.8 ms** | **18.84 req/s** | 1,596.1 ms | **1.88x** |
| **Cold (`diff_mode=on_pass`)** | 8 rollouts (`--verdict` + parallel Native/JS diff) | **2,020.3 ms** | **1,007.7 ms** | **3.96 req/s** | 2,326.4 ms | **1.15x** |
| **Warm (LRU Cache Hit)** | 16 rollouts (identical proof hashes) | **0.3 ms** | — | **60,339 req/s** | 0.2 ms | — |

> Stage 3 Native-vs-JS differential results are also cached independently by `sha256(bend_version | task_hash | main_code)` so multiple proof attempts sharing the same implementation skip redundant `clang` recompiles.

---

## Curated Vericoding Task Suite & Spec-Strength Audit (`tasks/`)

Every task includes immutable `SPEC.bend` + `LAWS.bend` + `HARNESS.bend`, a golden `reference/` solution, `adversarial/` cheat payloads, and `mutants/` adversarial bypasses verified via `kaos-rlvr audit-laws`:

| Task ID | Category | Difficulty | Proved Laws (`LAWS.bend`) | `audit-laws` Kill Rate |
|---|---|---|---|---|
| `alg_nat_arith` | Algorithms | Easy | `add_zero`, `add_succ`, `add_comm`, `mul_zero`, `mul_one`, `mul_succ` | **100.0%** (0 escapes) |
| `alg_insertion_sort` | Algorithms | Hard | `sort_sorted` (`Spec.Sorted`), `sort_perm` (`Spec.count`) | **100.0%** (0 escapes) |
| `sm_token_ledger` | State Machines | Medium | `step_conserves`, `replay_conserves`, `spend_exact`, `refund_exact` | **100.0%** (0 escapes) |
| `codec_rle_nat` | Codecs | Medium | `encode_empty`, `roundtrip`, `encode_coalesces_pair` | **100.0%** (0 escapes) |

---

## Quick Start

```bash
# 1. Install Bend 2.0.40 + Lean v4.34.0 (for --verdict)
curl -fsSL https://bend-lang.com/install.sh | sh
curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | \
  sh -s -- -y --no-modify-path --default-toolchain leanprover/lean4:v4.34.0
export PATH="$HOME/.bend/bin:$HOME/.elan/bin:$PATH"
export BEND_NO_TELEMETRY=1

# 2. Install kaos-RLVR
uv sync --python 3.13 --extra dev --extra distributed

# 3. Verify curated tasks, audit LAWS.bend specs, and run tests
uv run kaos-rlvr verify-tasks
uv run kaos-rlvr audit-laws --fail-on-escape
uv run pytest -v

# 4. Launch FastAPI scoring microservice
uv run kaos-rlvr serve --host 127.0.0.1 --port 8080
```

See **[USAGE.md](./USAGE.md)** for full CLI, HTTP API, `BendRLVREnv` RL training loop, Redis/PostgreSQL/S3 configuration, and task-authoring documentation.

---

## Anti-Reward-Hacking Guarantees

1. **Immutable human specs**: `SPEC.bend`, `LAWS.bend`, and `HARNESS.bend` are hashed into `task_hash` and materialized fresh per rollout into an isolated temporary sandbox.
2. **Static policy gate (`security.py`)**: Rejects `@unsafe`, `?TODO` / `?hole`, `def f?(...)`, foreign `.c`/`.js` imports, remote BendHub imports (`0x...`, `@...`), `..` traversal, `law` redefinitions, and `IO`/`Process`/`File`/`TCP`/`UDP`/`Chan` calls in `< 1 ms`.
3. **Lean-kernel `--verdict` gate**: Enforces `exit_code == 0`, `"ALL PROOFS CHECK"` in stdout, and absence of `"SOME PROOFS FAIL"`. `PASS`/`reward=1.0` requires `verdict_mode="required"` (default); `"auto"` falls back to TypeScript `--check-only` + Stage 3 when no Lean kernel is available, and `"skip"` never invokes Lean. `BendTT infrastructure` errors are `FAIL` (`0.0`) and are not cached.
4. **Parallel Native-vs-JS differential oracle**: Compiles and executes `HARNESS.bend` via both `clang` and Node.js to catch silent compiler backend divergence (`COMPILER_DIVERGENCE`). Reward `1.0` with `diff_mode="on_pass"`/`"always"` requires this oracle; `diff_mode="never"` skips it. Synthetic records require a Lean-verified `PASS` and are `diff_verified=true` only when Stage 3 ran; filter on `diff_verified` for a strictly zero-divergence dataset. `diff_mode="always"` is currently equivalent to `"on_pass"`.
5. **Automated `LAWS.bend` mutation auditor (`mutation.py`)**: Audits specifications against implementation mutants and adversarial bypasses to catch underspecified laws before training.

---

## Project Structure

```text
kaos-rlvr/
├── LICENSE
├── README.md
├── USAGE.md
├── AILog.md
├── pyproject.toml
├── src/kaos_rlvr/
│   ├── __init__.py
│   ├── models.py               # Pydantic schemas (scoring, batch, mutation audit)
│   ├── security.py             # Stage 0 anti-reward-hacking scanner
│   ├── tasks.py                # Immutable task registry & sandbox materializer
│   ├── cache.py                # Backwards-compatible ScoreStore SQLite facade
│   ├── storage/
│   │   ├── base.py             # CacheBackend / SyntheticStoreBackend / CompositeScoreStore
│   │   ├── sqlite.py           # MemoryCacheBackend, SQLiteCacheBackend, SQLiteSyntheticStore
│   │   ├── redis_cache.py      # Async Redis cache with L1 LRU read-through
│   │   ├── postgres_store.py   # Async PostgreSQL deduplicated synthetic store
│   │   ├── s3_export.py        # Partitioned JSONL + SHA-256 manifest S3 exporter
│   │   └── factory.py          # URI-driven create_store_from_env()
│   ├── engine.py               # Single-pass --verdict & parallel Stage 3 scoring engine
│   ├── mutation.py             # SpecAuditor (Tier A impl mutators + Tier B bypass suite)
│   ├── server.py               # FastAPI microservice
│   ├── env.py                  # Python Gym-style BendRLVREnv wrapper
│   └── cli.py                  # Typer CLI (verify-tasks, audit-laws, bench, serve, export)
├── tasks/
│   ├── alg_nat_arith/          # SPEC, LAWS, HARNESS, reference/, adversarial/, mutants/
│   ├── alg_insertion_sort/
│   ├── sm_token_ledger/
│   └── codec_rle_nat/
└── tests/
    ├── test_security.py
    ├── test_engine.py
    ├── test_server.py
    ├── test_env_and_synthetic.py
    ├── test_storage_backends.py
    └── test_mutation_auditor.py
```

---

## Contributing

1. Fork the repository and install dev dependencies (`uv sync --python 3.13 --extra dev --extra distributed`).
2. Ensure `uv run kaos-rlvr verify-tasks`, `uv run kaos-rlvr audit-laws --fail-on-escape`, and `uv run pytest -v` pass before submitting a pull request.

## License

Licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**. See [LICENSE](./LICENSE) for the full license text.
