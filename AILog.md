# AILog.md — kaos-RLVR

## Findings
- **Bend 2.0.40 CLI nuances**: `bend version` (not `bend --version`) prints `bend 2.0.40`. `bend --verdict` requires `leanprover/lean4:v4.34.0` (`elan`) or `$BENDTT` on first run to compile `~/.bend/bend2/bendtt.lean` into `~/.bend/bendtt/<hash>/bendtt` (3.3 MB native binary, ~24 s one-time build on Apple M1 Pro). Warm `--verdict` runs in **93.8 ms**!
- **Verdict exit code behavior in v2.0.40**: Verified in `bendlang/bend/bend2/main.ts` (`cli_verdict`) that v2.0.32+ exits with code `1` and prints `SOME PROOFS FAIL` if any imported def relies on `@unsafe` or foreign code — correcting the stale v2.0.13–2.0.16 caveat cited in `Bend1 and Bend2 ML Opportunities.pdf`.
- **Bend 2 proof rewrite semantics**: In `%e : P`, Bend substitutes the RHS of `e` for `_` to match the current goal and produces the next goal with `_` replaced by the LHS of `e`. Also, `Equal.sym` and `Equal.cong` take type params inside `(...)`, not `<...>`, and imported ADT constructors (`Spec.State`, `Spec.Spend`, `Spec.Run`) require module prefixes in patterns and expressions.
- **Measured M1 Pro throughput**:
  - `diff_mode=never`, `verdict_mode=required`, `concurrency=4`, `16 rollouts`: **1662.1 ms** wall (`mean=409.2 ms`, `p50=407.7 ms`, `p95=438.9 ms`, **9.63 rollouts/s** cold; **0.3 ms** / **61,925 req/s** warm LRU cache).
  - `diff_mode=on_pass`, `verdict_mode=required`, `concurrency=4`, `8 rollouts`: **2572.3 ms** wall (`mean=1055.6 ms`, `p50=1283.9 ms`, `p95=1818.8 ms`, **3.11 rollouts/s** cold; **0.2 ms** warm).

## Steps
1. Installed Bend `2.0.40` via `https://bend-lang.com/install.sh` and `elan` + `leanprover/lean4:v4.34.0`; compiled cached BendTT kernel (`~/.bend/bendtt/a3833940d171cdc9/bendtt`).
2. Scaffolded `kaos-RLVR` (`pyproject.toml`, `uv sync --python 3.13 --extra dev`).
3. Authored and live-verified 4 curated tasks (`alg_nat_arith`, `alg_insertion_sort`, `sm_token_ledger`, `codec_rle_nat`) + 9 adversarial cheat cases (`cheat_unsafe`, `cheat_todo`, `wrong_impl`).
4. Implemented `kaos_rlvr` (`models.py`, `security.py`, `tasks.py`, `cache.py`, `engine.py`, `server.py`, `env.py`, `cli.py`).
5. Wrote 16 unit and live integration tests (`test_security.py`, `test_engine.py`, `test_server.py`, `test_env_and_synthetic.py`).
6. Verified `kaos-rlvr verify-tasks`, `pytest -v` (16/16 passing), `kaos-rlvr bench`, and `kaos-rlvr export`.

## Issues & Fixes
- **Issue**: `bend PROOF.bend --verdict` initially failed without `lean` in `$PATH`. **Fix**: Provisioned `elan` with `leanprover/lean4:v4.34.0` (`--no-modify-path`) and configured `engine.py` to prepend `~/.bend/bin` and `~/.elan/bin` to subprocess `PATH` plus expose `verdict_kernel_available` in `/health`.
- **Issue**: `hatchling` editable build failed before `README.md` existed. **Fix**: Created `README.md` before `uv sync`.
- **Issue**: `sm_token_ledger` `replay(s, acts)` failed Bend's left-to-right termination check because `s` mutated before `acts` shrank. **Fix**: Reordered signature to `replay(acts, s)` so the shrinking list precedes `s`.

## Progress
- [x] Bend 2.0.40 + Lean v4.34.0 kernel provisioned and warm-tested
- [x] 4 curated tasks + 9 adversarial cases verified live (`--verdict` + Native C + Node.js)
- [x] `kaos_rlvr` engine, FastAPI service, `BendRLVREnv`, SQLite synthetic factory, and CLI complete
- [x] **Point 2 (Distributed Storage)**: Added `storage/` (`CacheBackend`, `SyntheticStoreBackend`, `RedisCacheBackend`, `PostgresSyntheticStore`, `S3SyntheticExporter`, URI factory) and `[distributed]` extras (`redis`, `psycopg[binary,pool]`, `boto3`).
- [x] **Point 3 (Single-Pass + Parallel Diff)**: Switched `BendRLVREngine` to single-pass `--verdict` (`1.88x` wall speedup on `diff=never`: `1596.1ms -> 849.2ms`, p50 `392.7ms -> 207.8ms`, `18.84 req/s`) and parallel `asyncio.gather` Stage 3 (`1.15x` on `on_pass`: `2326.4ms -> 2020.3ms`).
- [x] **Point 4 (LAWS.bend Mutation Auditor)**: Built `SpecAuditor` + `kaos-rlvr audit-laws` + `/v1/tasks/{id}/audit`; caught 3 real bypass loopholes (`noop_apply`, `max_instead_of_add`, `no_coalesce`) and hardened all 4 curated tasks to **100% law-kill rate (0 escapes)**.
- [x] 23/23 pytest tests passing in 7.65s.
