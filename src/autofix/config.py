"""Manifest loading. The per-project YAML is parsed through its own pydantic
model so a malformed manifest fails loudly at startup — never mid-pipeline
where a missing field would surface as a confusing agent error.

The manifest is what makes Autofix portable: point it at a new codebase by
writing config/<project>.yaml, never by touching agent or orchestrator code.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .schema import SignalSource, Tier


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectConfig(_Model):
    id: str = Field(min_length=1)
    #: owner/name on GitHub
    repo: str = Field(pattern=r"^[^/\s]+/[^/\s]+$")
    default_branch: str = "main"
    #: Directories the engineering-agent may touch.
    code_roots: list[str] = Field(min_length=1)


class SignalConfig(_Model):
    source: SignalSource
    kinds: list[str] = Field(min_length=1)
    #: GCP project holding the signal source (push-mode sources like firebase).
    gcp_project: Optional[str] = None
    #: Pull-mode cadence; None for push-mode (webhook/sink) sources.
    poll_minutes: Optional[int] = Field(default=None, gt=0)
    min_occurrences: int = Field(default=1, ge=1)
    #: Minimum hours between repeat dispatches of the same incident fingerprint.
    cooldown_hours: int = Field(default=24, gt=0)
    #: Error-storm guardrail: hard cap on pipeline runs triggered per UTC day
    #: across ALL fingerprints (each run spends Actions minutes + API credits).
    max_dispatches_per_day: int = Field(default=10, ge=1)


class TestConfig(_Model):
    setup: Optional[str] = None
    command: str = Field(min_length=1)
    repro_test_dir: str = Field(min_length=1)


class TiersConfig(_Model):
    #: The policy ceiling the ORCHESTRATOR enforces — triage only classifies.
    max_auto_fix_tier: Tier
    defaults: dict[str, Tier]


class PatternClassification(_Model):
    fixable: bool
    tier: Tier


class PatternConfig(_Model):
    id: str = Field(min_length=1)
    match: str = Field(min_length=1)
    classification: PatternClassification
    note: Optional[str] = None


class GithubConfig(_Model):
    token_env: str = "AUTOFIX_GITHUB_TOKEN"
    draft_pr: bool = True
    pr_label: str = "autofix"


class Manifest(_Model):
    project: ProjectConfig
    signals: list[SignalConfig] = Field(min_length=1)
    test: TestConfig
    tiers: TiersConfig
    patterns: list[PatternConfig] = Field(default_factory=list)
    github: GithubConfig


def manifest_path(config_dir: Path, project_id: str) -> Path:
    return config_dir / f"{project_id}.yaml"


def load_manifest(config_dir: Path, project_id: str) -> Manifest:
    raw = manifest_path(config_dir, project_id).read_text(encoding="utf-8")
    return Manifest.model_validate(yaml.safe_load(raw))
