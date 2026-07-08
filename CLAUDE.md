# Autofix — CLAUDE.md

Self-correcting maintenance pipeline. Phase 1 only: detect → triage → fix on
branch → validate → open draft PR. **Never merge, never deploy** — those are
Phase 2 stubs and a human decision.

## Stack
- TypeScript (strict, NodeNext ESM), Node 22
- zod for the schema contract, yaml for manifests, vitest for tests
- Runs in GitHub Actions; agents are Claude Code subagents in `.claude/agents/`

## Non-negotiables (apply to every agent and every change here)
1. Reproduction-first: no fix without a failing test that proves the bug.
   `ReportSchema` enforces this — do not weaken its `.refine()` checks.
2. Agents get minimum tools. Never widen an agent's tool list for convenience.
3. The engineering-agent works only on `autofix/incident-<id>` branches,
   never `main`.
4. All project specifics (test command, patterns, tiers, repo) come from
   `config/<project>.yaml` — never hardcode them in agents or adapters.
5. Confidence + open_questions are required output, not decoration.

## How the pipeline runs
- Manual/dev: `/run-pipeline` slash command against a test incident.
- Production: GitHub Actions workflow triggered on schedule (Firebase log
  poll) — see `src/ingestion/`.
- State: orchestrator persists a `PipelineRun` JSON after every transition.

## Conventions
- One schema file: `src/schema/index.ts`. All handoffs parse through it.
- snake_case field names in schema (it's the wire format agents emit).
- Keep this repo legible end-to-end in one sitting — prefer boring code,
  no framework abstractions.
