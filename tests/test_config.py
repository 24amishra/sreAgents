"""Manifest contract: config/<project>.yaml is the single source of project
specifics — these tests pin that the real manifests parse and that the
dispatcher-facing signal fields are present."""
from pathlib import Path

import pytest
from pydantic import ValidationError

from autofix.config import Manifest, load_manifest

CONFIG_DIR = Path(__file__).parents[1] / "config"


@pytest.mark.parametrize("project_id", ["snipe", "project.example"])
def test_real_manifests_parse(project_id):
    manifest = load_manifest(CONFIG_DIR, project_id)
    firebase = next(s for s in manifest.signals if s.source == "firebase")
    # Push-mode firebase signal: the deploy script reads these at deploy time.
    assert firebase.gcp_project == "snipe-a8330"
    assert firebase.min_occurrences == 2
    assert firebase.cooldown_hours == 24
    assert firebase.poll_minutes is None


def test_signal_defaults_for_pull_mode_sources():
    manifest = load_manifest(CONFIG_DIR, "snipe")
    raw = manifest.model_dump()
    raw["signals"] = [
        {"source": "sentry", "kinds": ["exception"], "poll_minutes": 15}
    ]
    signal = Manifest.model_validate(raw).signals[0]
    assert signal.gcp_project is None
    assert signal.cooldown_hours == 24  # sane default even if unused


def test_rejects_unknown_signal_fields():
    manifest = load_manifest(CONFIG_DIR, "snipe")
    raw = manifest.model_dump()
    raw["signals"][0]["webhook_url"] = "https://example.com"
    with pytest.raises(ValidationError):
        Manifest.model_validate(raw)
