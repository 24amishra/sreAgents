"""CLI entry — the only place real dependencies are wired together.

::

    autofix run --project snipe --payload path/to/raw.json --repo-root /path/to/snipe
    autofix resume <run_id> --repo-root /path/to/snipe

Everything above this file takes its dependencies (invoker, manifest, store)
as arguments; only here do the real filesystem, the real ``claude`` CLI, and
real paths get bound. That's what makes the pipeline testable without a
model in the loop — and portable: on a deployment server, ``--repo-root``
points at a clone of whichever target project this incident belongs to.

Path resolution (all overridable):
    AUTOFIX_ROOT   the autofix checkout — defaults to this package's repo
    --config-dir   default: $AUTOFIX_ROOT/config
    --state-dir    default: $AUTOFIX_ROOT/state
    --repo-root    the TARGET project clone — default: current directory
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .agents import create_claude_invoker
from .config import load_manifest, manifest_path
from .pipeline import PipelineDeps, ingest, run_to_completion
from .state import FileStore

_AUTOFIX_ROOT = Path(
    os.environ.get("AUTOFIX_ROOT", Path(__file__).resolve().parents[2])
)


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="target project clone the agents run against (default: cwd)",
    )
    p.add_argument("--config-dir", type=Path, default=_AUTOFIX_ROOT / "config")
    p.add_argument("--state-dir", type=Path, default=_AUTOFIX_ROOT / "state")
    p.add_argument("--max-turns", type=int, default=80)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="autofix")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="run the pipeline on a raw signal payload")
    run_p.add_argument("--project", required=True)
    run_p.add_argument("--payload", required=True, type=Path)
    _add_common(run_p)

    resume_p = sub.add_parser("resume", help="continue a crashed/interrupted run")
    resume_p.add_argument("run_id")
    _add_common(resume_p)

    args = parser.parse_args(argv)

    store = FileStore(args.state_dir)
    invoke = create_claude_invoker(
        agents_dir=_AUTOFIX_ROOT / ".claude" / "agents",
        cwd=args.repo_root,
        max_turns=args.max_turns,
    )

    def deps_for(project_id: str) -> PipelineDeps:
        return PipelineDeps(
            invoke=invoke,
            manifest=load_manifest(args.config_dir, project_id),
            manifest_file=manifest_path(args.config_dir, project_id).resolve(),
            save=store.save,
        )

    if args.cmd == "resume":
        run = store.load(args.run_id)
        print(f'resuming {run.run_id} from status "{run.status}"')
        run = run_to_completion(run, deps_for(run.incident.project_id))
    else:
        deps = deps_for(args.project)
        raw_payload = args.payload.read_text(encoding="utf-8")
        run = ingest(raw_payload, args.project, deps)
        print(f"ingested → {run.run_id} (incident {run.incident.id})")
        run = run_to_completion(run, deps)

    print(f"\nfinal status: {run.status}")
    if run.status == "halted":
        print(f"halt reason:  {run.halt_reason}")
    if run.status == "pr_opened":
        print(f"PR:           {run.pr_url}")
    print(f"state file:   {args.state_dir / (run.run_id + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
