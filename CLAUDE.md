# Autofix — CLAUDE.md

Self-correcting maintenance pipeline. Phase 1 only: detect → triage → fix on
branch → validate → open draft PR. **Never merge, never deploy** — those are
Phase 2 stubs and a human decision.

## Stack
- Python 3.10+ (src layout, `pip install -e ".[dev]"` into `.venv/`)
- pydantic v2 for the schema contract, PyYAML for manifests, pytest for tests
- Agents are Claude Code subagents in `.claude/agents/`, spawned headless via
  `claude -p` with `--allowedTools` taken from each agent's frontmatter
- Deliberately target-language-agnostic: target repos may be any stack; the
  test command comes from the manifest

## Non-negotiables (apply to every agent and every change here)
1. Reproduction-first: no fix without a failing test that proves the bug.
   The `Report` model enforces this — do not weaken its model_validator.
2. Agents get minimum tools. Never widen an agent's tool list for convenience.
3. The engineering-agent works only on `autofix/incident-<id>` branches,
   never `main`. Only the reporter pushes, and only after validation passes.
4. All project specifics (test command, patterns, tiers, repo) come from
   `config/<project>.yaml` — never hardcode them in agents or orchestrator.
5. Confidence + open_questions are required output, not decoration.
6. Agents decide facts; the orchestrator decides policy (tier ceiling,
   halt conditions). Keep it that way.

## How the pipeline runs
- Manual/dev: `/run-pipeline` slash command, or
  `.venv/bin/autofix run --project <id> --payload <file> --repo-root <target>`
- Resume after crash: `.venv/bin/autofix resume <run_id>` — state is
  persisted atomically to `state/<run_id>.json` after every transition.
- Production: event-driven, no server. Cloud Logging sink → Pub/Sub →
  dispatcher Cloud Function (`infra/dispatcher/`, Firebase codebase `autofix`
  in the target's GCP project; Firestore ledger `autofix_incidents` does
  dedup/threshold/cooldown) → GitHub `repository_dispatch` →
  `.github/workflows/autofix.yml` runs `autofix run` on an Actions runner.
  Dispatcher policy values are generated from `config/<project>.yaml` at
  deploy time by `scripts/deploy_dispatcher.sh`, never hardcoded.

## Conventions
- One schema module: `src/autofix/schema.py`. All handoffs validate through it.
- snake_case field names in schema (it's the wire format agents emit);
  `extra="forbid"` everywhere — unknown agent fields are contract violations.
- Keep this repo legible end-to-end in one sitting — prefer boring code,
  no framework abstractions.
