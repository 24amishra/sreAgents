"""PipelineRun persistence — the crash-safety layer.

Two rules make this safe:

1. Every state change goes through :func:`transition`, which rebuilds and
   re-validates the whole PipelineRun. An invalid state can never be
   constructed, so an invalid state can never be persisted or resumed.

2. Writes are atomic: write to a temp file, then ``os.replace`` (rename(2)).
   A crash mid-write leaves the previous good state intact, never a torn file.

Recovery is therefore trivial: load the last saved run and re-enter the state
machine — ``advance()`` dispatches on ``run.status``, so it continues from
exactly where the crash happened.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .schema import PipelineRun


def transition(run: PipelineRun, **patch: Any) -> PipelineRun:
    """Apply a patch and stamp updated_at; full re-validation makes illegal
    states unrepresentable."""
    data = run.model_dump(mode="json")
    for key, value in patch.items():
        data[key] = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    return PipelineRun.model_validate(data)


class FileStore:
    """One JSON file per run under state_dir; the filename is the run_id."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir

    def _file_for(self, run_id: str) -> Path:
        return self.state_dir / f"{run_id}.json"

    def save(self, run: PipelineRun) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self._file_for(run.run_id)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)  # atomic on POSIX: never a torn state file

    def load(self, run_id: str) -> PipelineRun:
        raw = self._file_for(run_id).read_text(encoding="utf-8")
        return PipelineRun.model_validate_json(raw)
