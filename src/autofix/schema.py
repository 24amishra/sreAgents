"""Shared schema — the single source of truth for every handoff in the pipeline.

    monitoring-agent   produces  Incident
    triage-agent       produces  Ticket            (Incident + classification)
    engineering-agent  produces  Report            (only if ticket.fixable)
    validation-agent   produces  ValidationResult  (independent re-check)
    reporter-agent     consumes  all of the above, opens the draft PR

The orchestrator wraps everything in a PipelineRun and persists it after
every transition, so a crash mid-pipeline never loses an incident.

Agents emit JSON; every handoff is parsed through these pydantic models, so a
malformed or contract-violating document is rejected at the boundary.
``extra="forbid"`` means an agent inventing unexpected fields fails loudly
instead of silently passing garbage downstream.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SignalSource = Literal["firebase", "sentry", "generic-webhook", "log-file"]
Severity = Literal["low", "medium", "high", "critical"]

# Fix tiers:
#   0 — mechanical: missing null guard, typo, obvious off-by-one. ~One line.
#   1 — localized logic bug: confined to one function/file.
#   2 — cross-module: multiple files or a shared type change.
#   3 — architectural / security-sensitive / data-model. NEVER auto-fixed.
# The per-project manifest sets max_auto_fix_tier (Phase 1 default: 1);
# the ORCHESTRATOR enforces it — triage only classifies.
Tier = Literal[0, 1, 2, 3]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Incident — a raw signal, normalized. Produced by monitoring-agent, which
# does ingestion ONLY: no classification, no diagnosis, no code access.
# ---------------------------------------------------------------------------

class Incident(_Model):
    #: Stable fingerprint hash (project + source + error signature) so
    #: repeat occurrences dedupe to the same id.
    id: str = Field(min_length=1)
    #: Matches ``project.id`` in the target's config/<project>.yaml manifest.
    project_id: str = Field(min_length=1)
    source: SignalSource
    #: Source-specific kind, e.g. "cloud-function-error", "crashlytics-crash".
    signal_type: str = Field(min_length=1)
    #: The original signal, untouched — audit trail and input for triage/repro.
    raw_payload: Any
    first_seen: datetime
    occurrence_count: int = Field(ge=1)
    #: Monitoring's rough guess only — triage-agent owns the real classification.
    severity_guess: Severity


# ---------------------------------------------------------------------------
# Ticket — Incident + triage classification. Produced by triage-agent, which
# decides but never writes code and never invokes other agents' tools.
# ---------------------------------------------------------------------------

class Ticket(_Model):
    incident: Incident
    #: Is this plausibly fixable by a code change (vs. noise, infra, config)?
    fixable: bool
    tier: Tier
    #: 0–1. Low confidence + fixable still proceeds; confidence surfaces in the PR.
    confidence: float = Field(ge=0, le=1)
    #: Why triage decided what it decided — shown verbatim in the PR body.
    reasoning: str = Field(min_length=1)
    #: Pattern-library id when a deterministic rule made the call; None when
    #: LLM judgment did.
    matched_pattern: Optional[str]


# ---------------------------------------------------------------------------
# Report — what the engineering-agent actually did on its branch.
# Reproduction-first is enforced structurally: a Report claiming a fix with
# no reproduction test that failed before the fix is invalid by contract.
# ---------------------------------------------------------------------------

class TestSuiteResult(_Model):
    #: Exact command run, from the manifest's ``test.command``.
    command: str
    passed: bool
    #: Last ~50 lines of runner output — evidence without a full log dump.
    output_tail: str


class ReproductionTest(_Model):
    #: Path of the new test file (or file containing the new case).
    path: str = Field(min_length=1)
    #: MUST be true — proves the test demonstrates the bug.
    failed_before_fix: bool
    passes_after_fix: bool


class Report(_Model):
    incident_id: str = Field(min_length=1)
    #: Always ``autofix/incident-<id>``. The engineering-agent never touches
    #: any other branch.
    branch: str = Field(min_length=1)
    #: False = could not reproduce; the agent stopped rather than guessing.
    fix_attempted: bool
    diff_summary: str = Field(min_length=1)
    files_changed: list[str]
    #: None only when fix_attempted is False.
    reproduction_test: Optional[ReproductionTest]
    #: Full-suite result after the fix. None only when fix_attempted is False.
    test_suite: Optional[TestSuiteResult]
    #: First-class output: everything the agent is unsure about.
    open_questions: list[str]
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _reproduction_first(self) -> "Report":
        if self.fix_attempted:
            if self.reproduction_test is None or not self.reproduction_test.failed_before_fix:
                raise ValueError(
                    "reproduction-first violated: a fix requires a reproduction "
                    "test that failed before the fix"
                )
            if self.test_suite is None:
                raise ValueError("a fix requires a full test-suite run")
        return self


# ---------------------------------------------------------------------------
# ValidationResult — independent verification by validation-agent, which
# never modifies code and never grades its own homework (it didn't write any).
# ---------------------------------------------------------------------------

class ValidationCheck(_Model):
    #: e.g. "full-suite-rerun", "reproduction-test-replay",
    #: "original-failure-simulated".
    name: str = Field(min_length=1)
    passed: bool
    #: Command run + output excerpt — concrete evidence, not an assertion.
    evidence: str = Field(min_length=1)


class ValidationResult(_Model):
    incident_id: str = Field(min_length=1)
    branch: str = Field(min_length=1)
    passed: bool
    checks: list[ValidationCheck] = Field(min_length=1)
    #: Required when passed is False — validation reports why, never fixes.
    failure_reason: Optional[str]

    @model_validator(mode="after")
    def _failed_needs_reason(self) -> "ValidationResult":
        if not self.passed and self.failure_reason is None:
            raise ValueError("a failed validation must say why it failed")
        return self


# ---------------------------------------------------------------------------
# PipelineRun — the orchestrator's envelope. Persisted after every state
# transition so a crash mid-pipeline loses nothing.
# ---------------------------------------------------------------------------

PipelineStatus = Literal[
    "ingested",       # Incident normalized, awaiting triage
    "triaged",        # Ticket produced
    "fix_attempted",  # engineering-agent finished (or stopped) — Report present
    "validated",      # validation-agent finished — ValidationResult present
    "pr_opened",      # draft PR created; terminal success state for Phase 1
    "halted",         # stopped early — halt_reason says why
]

TERMINAL_STATUSES: frozenset[str] = frozenset({"pr_opened", "halted"})


class PipelineRun(_Model):
    run_id: str = Field(min_length=1)
    status: PipelineStatus
    incident: Incident
    ticket: Optional[Ticket]
    report: Optional[Report]
    validation: Optional[ValidationResult]
    #: Set only in pr_opened. Always a DRAFT PR — merging is the human's job.
    pr_url: Optional[str]
    #: e.g. "triage: not fixable (noise)", "tier 3 exceeds max_auto_fix_tier".
    halt_reason: Optional[str]
    updated_at: datetime

    @field_validator("pr_url")
    @classmethod
    def _pr_url_is_http(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("pr_url must be an http(s) URL")
        return v
