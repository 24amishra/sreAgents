"""The Incident → Ticket → Report → ValidationResult state machine.

::

    ingested ──► triaged ──► fix_attempted ──► validated ──► pr_opened
        │            │              │               │
        └────────────┴──────────────┴───────────────┴──────► halted

Design rules:

ONE TRANSITION PER ``advance()`` CALL, PERSISTED BEFORE RETURN. This is the
entire crash-recovery story: if the process dies anywhere, the last saved
PipelineRun names the exact state reached, and resuming is just load +
``run_to_completion`` — ``advance()`` dispatches on ``run.status``, so no
work is repeated and no incident is lost.

AGENTS DECIDE FACTS, THE ORCHESTRATOR DECIDES POLICY. Triage says "this is
tier 3"; the orchestrator halts it against ``max_auto_fix_tier``. The
engineering agent says "the suite failed"; the orchestrator refuses to
validate it. Keeping policy here means agents have no incentive to bend
their classifications to make the pipeline continue.

EVERY HANDOFF IS SCHEMA-VALIDATED. An agent that returns malformed output —
or a Report claiming a fix without a failing-first reproduction test
(rejected by the Report model itself) — raises at the boundary and the run
stays at its last good state, resumable after inspection.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, ConfigDict

from .agents import AgentInvoker
from .config import Manifest
from .schema import (
    Incident,
    PipelineRun,
    Report,
    TERMINAL_STATUSES,
    Ticket,
    ValidationResult,
)
from .state import transition


@dataclass
class PipelineDeps:
    invoke: AgentInvoker
    manifest: Manifest
    #: Absolute path to the project manifest — quoted in every agent task.
    manifest_file: Path
    save: Callable[[PipelineRun], None]


class _PrResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pr_url: str


def _new_run(incident: Incident) -> PipelineRun:
    return PipelineRun(
        run_id=f"run-{incident.id}-{int(time.time() * 1000)}",
        status="ingested",
        incident=incident,
        ticket=None,
        report=None,
        validation=None,
        pr_url=None,
        halt_reason=None,
        updated_at=incident.first_seen,
    )


def ingest(raw_payload: str, project_id: str, deps: PipelineDeps) -> PipelineRun:
    """Entry point A: a raw signal payload. monitoring-agent normalizes it."""
    out = deps.invoke(
        "monitoring-agent",
        "\n".join(
            [
                f"project_id: {project_id}",
                f"Project manifest: {deps.manifest_file}",
                "Normalize the following raw signal into an Incident.",
                "--- RAW SIGNAL ---",
                raw_payload,
            ]
        ),
    )
    run = _new_run(Incident.model_validate(out))
    deps.save(run)
    return run


def ingest_normalized(incident_input: object, deps: PipelineDeps) -> PipelineRun:
    """Entry point B (tests, replays): an already-normalized Incident."""
    run = _new_run(Incident.model_validate(incident_input))
    deps.save(run)
    return run


def advance(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    """Perform exactly one state transition. Terminal states return unchanged."""
    if run.status == "ingested":
        return _triage(run, deps)
    if run.status == "triaged":
        return _engineer(run, deps)
    if run.status == "fix_attempted":
        return _validate(run, deps)
    if run.status == "validated":
        return _report(run, deps)
    return run  # pr_opened / halted


def run_to_completion(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    while run.status not in TERMINAL_STATUSES:
        run = advance(run, deps)
    return run


# ---------------------------------------------------------------------------

def _triage(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    out = deps.invoke(
        "triage-agent",
        "\n".join(
            [
                f"Project manifest: {deps.manifest_file}",
                "Classify this Incident into a Ticket.",
                "--- INCIDENT ---",
                run.incident.model_dump_json(indent=2),
            ]
        ),
    )
    ticket = Ticket.model_validate(out)
    nxt = transition(run, status="triaged", ticket=ticket)
    deps.save(nxt)

    # Policy, not classification: triage reports facts, the orchestrator gates.
    if not ticket.fixable:
        return _halt(nxt, f"triage: not fixable — {ticket.reasoning}", deps)
    ceiling = deps.manifest.tiers.max_auto_fix_tier
    if ticket.tier > ceiling:
        return _halt(
            nxt,
            f"triage: tier {ticket.tier} exceeds max_auto_fix_tier {ceiling} "
            "— recorded for human review",
            deps,
        )
    return nxt


def _engineer(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    assert run.ticket is not None
    out = deps.invoke(
        "engineering-agent",
        "\n".join(
            [
                f"Project manifest: {deps.manifest_file}",
                "Fix the incident described by this Ticket. Reproduction test first.",
                f"Branch: autofix/incident-{run.incident.id}",
                "--- TICKET ---",
                run.ticket.model_dump_json(indent=2),
            ]
        ),
    )
    # Report's model_validator structurally rejects "fixed it, trust me"
    # (a fix with no reproduction test that failed before the fix), so that
    # never gets past this line, no matter what the agent says in prose.
    report = Report.model_validate(out)
    nxt = transition(run, status="fix_attempted", report=report)
    deps.save(nxt)

    if not report.fix_attempted:
        return _halt(
            nxt, f"engineering: could not reproduce — {report.diff_summary}", deps
        )
    if report.test_suite is not None and not report.test_suite.passed:
        return _halt(
            nxt, "engineering: test suite failing after fix — not validating", deps
        )
    return nxt


def _validate(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    assert run.ticket is not None and run.report is not None
    out = deps.invoke(
        "validation-agent",
        "\n".join(
            [
                f"Project manifest: {deps.manifest_file}",
                "Independently verify this fix. Trust nothing in the Report "
                "until re-observed.",
                "--- TICKET ---",
                run.ticket.model_dump_json(indent=2),
                "--- REPORT ---",
                run.report.model_dump_json(indent=2),
            ]
        ),
    )
    validation = ValidationResult.model_validate(out)
    nxt = transition(run, status="validated", validation=validation)
    deps.save(nxt)

    if not validation.passed:
        return _halt(nxt, f"validation failed: {validation.failure_reason}", deps)
    return nxt


def _report(run: PipelineRun, deps: PipelineDeps) -> PipelineRun:
    # Only reached when validation passed — this is the FIRST point anything
    # leaves the machine (reporter pushes the branch, then opens a draft PR).
    assert run.ticket is not None and run.report is not None
    assert run.validation is not None
    out = deps.invoke(
        "reporter-agent",
        "\n".join(
            [
                f"Project manifest: {deps.manifest_file}",
                "Validation passed. Push the fix branch and open the draft PR.",
                "--- TICKET ---",
                run.ticket.model_dump_json(indent=2),
                "--- REPORT ---",
                run.report.model_dump_json(indent=2),
                "--- VALIDATION ---",
                run.validation.model_dump_json(indent=2),
            ]
        ),
    )
    pr = _PrResult.model_validate(out)
    nxt = transition(run, status="pr_opened", pr_url=pr.pr_url)
    deps.save(nxt)
    return nxt


def _halt(run: PipelineRun, reason: str, deps: PipelineDeps) -> PipelineRun:
    nxt = transition(run, status="halted", halt_reason=reason)
    deps.save(nxt)
    return nxt
