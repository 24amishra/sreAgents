"""State-machine tests with a fake invoker — no model in the loop.

These pin the orchestrator's POLICY behavior:
  - the happy path persists every intermediate state in order
  - the tier ceiling halts BEFORE the engineering agent is ever invoked
  - "could not reproduce" halts before validation
  - failed validation halts before the reporter (nothing leaves the machine)
  - resuming a persisted run re-enters exactly where it left off
"""
from pathlib import Path

from autofix.config import Manifest
from autofix.pipeline import PipelineDeps, ingest_normalized, run_to_completion
from autofix.schema import PipelineRun

from test_schema import INCIDENT, REPORT, TICKET, VALIDATION

MANIFEST = Manifest.model_validate(
    {
        "project": {
            "id": "snipe",
            "repo": "24amishra/snipe",
            "code_roots": ["functions/src"],
        },
        "signals": [{"source": "firebase", "kinds": ["cloud-function-error"]}],
        "test": {"command": "npx vitest run", "repro_test_dir": "functions/src/__tests__"},
        "tiers": {"max_auto_fix_tier": 1, "defaults": {"null-guard": 0}},
        "github": {},
    }
)


class FakeInvoker:
    """Returns canned JSON per agent and records the invocation order."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, agent_name, task):
        self.calls.append(agent_name)
        return self.responses[agent_name]


def make_deps(responses):
    invoker = FakeInvoker(responses)
    saved = []
    deps = PipelineDeps(
        invoke=invoker,
        manifest=MANIFEST,
        manifest_file=Path("/tmp/snipe.yaml"),
        save=lambda run: saved.append(run),
    )
    return deps, invoker, saved


HAPPY = {
    "triage-agent": TICKET,
    "engineering-agent": REPORT,
    "validation-agent": VALIDATION,
    "reporter-agent": {"pr_url": "https://github.com/24amishra/snipe/pull/7"},
}


def test_happy_path_persists_every_state_in_order():
    deps, invoker, saved = make_deps(HAPPY)
    run = ingest_normalized(INCIDENT, deps)
    run = run_to_completion(run, deps)

    assert run.status == "pr_opened"
    assert run.pr_url == "https://github.com/24amishra/snipe/pull/7"
    assert [r.status for r in saved] == [
        "ingested",
        "triaged",
        "fix_attempted",
        "validated",
        "pr_opened",
    ]
    assert invoker.calls == [
        "triage-agent",
        "engineering-agent",
        "validation-agent",
        "reporter-agent",
    ]


def test_tier_ceiling_halts_before_engineering_is_invoked():
    over_ceiling = {**TICKET, "tier": 3}
    deps, invoker, saved = make_deps({**HAPPY, "triage-agent": over_ceiling})
    run = run_to_completion(ingest_normalized(INCIDENT, deps), deps)

    assert run.status == "halted"
    assert "exceeds max_auto_fix_tier" in run.halt_reason
    assert run.ticket is not None  # classification recorded for the human
    assert "engineering-agent" not in invoker.calls


def test_not_fixable_halts_with_triage_reasoning():
    noise = {**TICKET, "fixable": False, "tier": 3, "reasoning": "Quota exhaustion, not a code bug."}
    deps, invoker, _ = make_deps({**HAPPY, "triage-agent": noise})
    run = run_to_completion(ingest_normalized(INCIDENT, deps), deps)

    assert run.status == "halted"
    assert "Quota exhaustion" in run.halt_reason
    assert invoker.calls == ["triage-agent"]


def test_could_not_reproduce_halts_before_validation():
    no_repro = {
        **REPORT,
        "fix_attempted": False,
        "diff_summary": "No changes made: could not reproduce locally.",
        "files_changed": [],
        "reproduction_test": None,
        "test_suite": None,
    }
    deps, invoker, _ = make_deps({**HAPPY, "engineering-agent": no_repro})
    run = run_to_completion(ingest_normalized(INCIDENT, deps), deps)

    assert run.status == "halted"
    assert "could not reproduce" in run.halt_reason
    assert "validation-agent" not in invoker.calls


def test_failed_validation_halts_before_reporter():
    failed = {
        **VALIDATION,
        "passed": False,
        "checks": [
            {"name": "full-suite-rerun", "passed": False, "evidence": "2 failed"}
        ],
        "failure_reason": "Reproduction test also passes on the base branch — it never reproduced the bug.",
    }
    deps, invoker, _ = make_deps({**HAPPY, "validation-agent": failed})
    run = run_to_completion(ingest_normalized(INCIDENT, deps), deps)

    assert run.status == "halted"
    assert "never reproduced" in run.halt_reason
    # Nothing left the machine: the reporter (push + PR) was never invoked.
    assert "reporter-agent" not in invoker.calls


def test_resume_from_persisted_state_skips_completed_stages():
    # Simulate a crash right after triage was persisted.
    crashed = PipelineRun.model_validate(
        {
            "run_id": "run-resume-test",
            "status": "triaged",
            "incident": INCIDENT,
            "ticket": TICKET,
            "report": None,
            "validation": None,
            "pr_url": None,
            "halt_reason": None,
            "updated_at": "2026-07-07T17:05:00Z",
        }
    )
    deps, invoker, _ = make_deps(HAPPY)
    run = run_to_completion(crashed, deps)

    assert run.status == "pr_opened"
    # Triage was NOT re-run — advance() dispatched straight to engineering.
    assert invoker.calls == ["engineering-agent", "validation-agent", "reporter-agent"]
