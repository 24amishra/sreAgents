"""Contract tests: the schema IS the agreement between agents — these tests
pin its load-bearing rules, most importantly reproduction-first."""
import pytest
from pydantic import ValidationError

from autofix.schema import (
    Incident,
    PipelineRun,
    Report,
    Ticket,
    ValidationResult,
)

INCIDENT = {
    "id": "snipe-fb-3f9a1c",
    "project_id": "snipe",
    "source": "firebase",
    "signal_type": "cloud-function-error",
    "raw_payload": {
        "message": "TypeError: Cannot read properties of undefined (reading 'totalScore')",
        "function": "awardDailyWinners",
    },
    "first_seen": "2026-07-07T17:03:00Z",
    "occurrence_count": 4,
    "severity_guess": "high",
}

TICKET = {
    "incident": INCIDENT,
    "fixable": True,
    "tier": 0,
    "confidence": 0.9,
    "reasoning": "Matches undefined-property-read pattern; likely missing null guard.",
    "matched_pattern": "undefined-property-read",
}

REPORT = {
    "incident_id": "snipe-fb-3f9a1c",
    "branch": "autofix/incident-snipe-fb-3f9a1c",
    "fix_attempted": True,
    "diff_summary": "Guard against missing leaderboard entry in awardDailyWinners.",
    "files_changed": ["functions/src/index.ts"],
    "reproduction_test": {
        "path": "functions/src/__tests__/awardDailyWinners.test.ts",
        "failed_before_fix": True,
        "passes_after_fix": True,
    },
    "test_suite": {"command": "npx vitest run", "passed": True, "output_tail": "12 passed"},
    "open_questions": ["Does an empty group ever reach this code path?"],
    "confidence": 0.85,
}

VALIDATION = {
    "incident_id": "snipe-fb-3f9a1c",
    "branch": "autofix/incident-snipe-fb-3f9a1c",
    "passed": True,
    "checks": [
        {"name": "full-suite-rerun", "passed": True, "evidence": "npx vitest run → 12 passed"},
        {
            "name": "original-failure-simulated",
            "passed": True,
            "evidence": "invoked awardDailyWinners with missing entry → no throw",
        },
    ],
    "failure_reason": None,
}


def test_round_trips_full_happy_path_chain():
    incident = Incident.model_validate(INCIDENT)
    assert incident.id == "snipe-fb-3f9a1c"
    Ticket.model_validate(TICKET)
    Report.model_validate(REPORT)
    ValidationResult.model_validate(VALIDATION)
    run = PipelineRun.model_validate(
        {
            "run_id": "run-001",
            "status": "pr_opened",
            "incident": INCIDENT,
            "ticket": TICKET,
            "report": REPORT,
            "validation": VALIDATION,
            "pr_url": "https://github.com/24amishra/snipe/pull/1",
            "halt_reason": None,
            "updated_at": "2026-07-07T17:10:00Z",
        }
    )
    assert run.status == "pr_opened"
    # JSON round-trip survives intact
    assert PipelineRun.model_validate_json(run.model_dump_json()) == run


def test_rejects_fix_without_failing_first_reproduction():
    trust_me = {**REPORT, "reproduction_test": None}
    with pytest.raises(ValidationError, match="reproduction-first"):
        Report.model_validate(trust_me)

    never_failed = {
        **REPORT,
        "reproduction_test": {**REPORT["reproduction_test"], "failed_before_fix": False},
    }
    with pytest.raises(ValidationError, match="reproduction-first"):
        Report.model_validate(never_failed)


def test_accepts_honest_could_not_reproduce_report():
    honest = Report.model_validate(
        {
            "incident_id": "snipe-fb-3f9a1c",
            "branch": "autofix/incident-snipe-fb-3f9a1c",
            "fix_attempted": False,
            "diff_summary": "No changes made: could not reproduce the failure locally.",
            "files_changed": [],
            "reproduction_test": None,
            "test_suite": None,
            "open_questions": ["Failure may depend on production Firestore state."],
            "confidence": 0.2,
        }
    )
    assert honest.fix_attempted is False


def test_rejects_failed_validation_without_reason():
    with pytest.raises(ValidationError, match="why it failed"):
        ValidationResult.model_validate(
            {
                "incident_id": "x",
                "branch": "autofix/incident-x",
                "passed": False,
                "checks": [{"name": "full-suite-rerun", "passed": False, "evidence": "2 failed"}],
                "failure_reason": None,
            }
        )


def test_rejects_unknown_fields_from_agents():
    with pytest.raises(ValidationError):
        Incident.model_validate({**INCIDENT, "vibes": "immaculate"})
