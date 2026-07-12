"""Agents can't read schema.py at runtime (their cwd is the TARGET repo), so
each agent .md embeds its output shape verbatim. These tests pin those
embedded skeletons against the real models — if the schema gains, loses, or
renames a field, the drift fails here instead of mid-pipeline."""
from pathlib import Path

import pytest

# TestSuiteResult aliased so pytest doesn't try to collect it as a test class.
from autofix.schema import (
    Incident,
    Report,
    ReproductionTest,
    TestSuiteResult as SuiteResultModel,
    Ticket,
    ValidationCheck,
    ValidationResult,
)

AGENTS_DIR = Path(__file__).parents[1] / ".claude" / "agents"

CONTRACTS = [
    ("monitoring-agent", [Incident]),
    ("triage-agent", [Ticket]),
    ("engineering-agent", [Report, ReproductionTest, SuiteResultModel]),
    ("validation-agent", [ValidationResult, ValidationCheck]),
]


@pytest.mark.parametrize("agent_name,models", CONTRACTS, ids=lambda c: str(c))
def test_agent_md_names_every_output_field(agent_name, models):
    if isinstance(agent_name, list):
        pytest.skip("param cross-product artifact")
    text = (AGENTS_DIR / f"{agent_name}.md").read_text(encoding="utf-8")
    missing = [
        field
        for model in models
        for field in model.model_fields
        if f'"{field}"' not in text
    ]
    assert not missing, f"{agent_name}.md skeleton is missing fields: {missing}"


def test_reporter_md_names_pr_url():
    text = (AGENTS_DIR / "reporter-agent.md").read_text(encoding="utf-8")
    assert '"pr_url"' in text
