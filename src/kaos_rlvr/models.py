"""Pydantic data contracts for kaos-RLVR."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

RewardMode = Literal["tiered_verifiable", "strict_binary"]
DiffMode = Literal["on_pass", "always", "never"]
VerdictMode = Literal["required", "auto", "skip"]
VerdictType = Literal[
    "PASS",
    "FAIL",
    "REJECTED_POLICY",
    "COMPILER_DIVERGENCE",
    "TIMEOUT",
]


class TaskInfo(BaseModel):
    """Public metadata for a curated RLVR vericoding task."""

    id: str
    title: str
    category: Literal["algorithms", "state_machines", "codecs"]
    difficulty: Literal["easy", "medium", "hard"]
    description: str
    task_hash: str
    spec_code: str
    laws_code: str
    harness_code: str
    prompt: str
    required_symbols: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)


class ScoreRequest(BaseModel):
    """Single rollout scoring request."""

    task_id: str = Field(..., min_length=1, max_length=128)
    main_code: str = Field(..., min_length=1)
    proof_code: str = Field(..., min_length=1)
    reward_mode: RewardMode = "tiered_verifiable"
    diff_mode: DiffMode = "on_pass"
    verdict_mode: VerdictMode = "required"
    use_cache: bool = True
    record_synthetic: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class BatchScoreRequest(BaseModel):
    """Batch rollout scoring request for parallel RLVR training steps."""

    rollouts: list[ScoreRequest] = Field(..., min_length=1, max_length=512)
    max_concurrency: int | None = Field(default=None, ge=1, le=64)


class StageStatus(BaseModel):
    """Execution telemetry for a single verification stage."""

    passed: bool
    skipped: bool = False
    timed_out: bool = False
    latency_ms: float = 0.0
    exit_code: int | None = None
    summary: str = ""
    stderr: str = ""


class ScoreResult(BaseModel):
    """Structured reward and formal verification diagnostics for one rollout."""

    task_id: str
    reward: float = Field(..., ge=0.0, le=1.0)
    verdict: VerdictType
    proof_hash: str
    cache_hit: bool = False
    compiler_divergence: bool = False
    total_latency_ms: float = 0.0
    stages: dict[str, StageStatus] = Field(default_factory=dict)
    diagnostics: list[str] = Field(default_factory=list)


class BatchSummary(BaseModel):
    """Aggregate throughput and reward metrics for a scored batch."""

    count: int
    pass_count: int
    pass_rate: float
    cache_hits: int
    divergences: int
    total_wall_ms: float
    mean_ms: float
    p50_ms: float
    p95_ms: float
    throughput_rps: float


class BatchScoreResponse(BaseModel):
    """Response payload for /v1/score/batch."""

    results: list[ScoreResult]
    summary: BatchSummary


class SyntheticStats(BaseModel):
    """Aggregate statistics for the verified synthetic formal-data store."""

    total_records: int
    by_task: dict[str, int]
    bend_versions: list[str]


MutantKind = Literal["impl_mutation", "adversarial_bypass"]
MutantOutcome = Literal[
    "KILLED_BY_LAWS",
    "KILLED_BY_HARNESS_ONLY",
    "SURVIVED_ALL",
    "INVALID_MUTANT",
]


class MutantReport(BaseModel):
    """Audit outcome for a single implementation mutant or adversarial bypass."""

    name: str
    kind: MutantKind
    operator: str
    description: str
    outcome: MutantOutcome
    laws_verdict: str
    harness_passed: bool
    latency_ms: float = 0.0
    reward_hack_risk: bool = False


class SpecAuditReport(BaseModel):
    """Specification-strength mutation report for a curated RLVR task."""

    task_id: str
    task_hash: str
    total_mutants: int
    killed_by_laws: int
    killed_by_harness_only: int
    survived_all: int
    invalid_mutants: int
    law_kill_rate: float
    overall_kill_rate: float
    reward_hack_escapes: list[str] = Field(default_factory=list)
    mutants: list[MutantReport] = Field(default_factory=list)

