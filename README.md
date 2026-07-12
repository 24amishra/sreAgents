# Autofix

Self-correcting maintenance layer for side projects. Watches production
signals, decides whether an issue is auto-fixable, has a coding agent produce
and validate a fix on an isolated branch, and opens a **draft PR** with a full
report. A human reviews and merges every PR.

**Phase 1 scope (current): detect → triage → fix on a branch → validate → open PR.**
No auto-deploy. No auto-merge. Deploy targets are stubbed in
`src/autofix/adapters/deploy_targets/` as a documented future phase.

The orchestrator is Python and target-language-agnostic: it runs on its own
server (or anywhere), and everything project-specific — stack, test command,
patterns, tiers — lives in a `config/<project>.yaml` manifest. First
integration: [Snipe](https://github.com/24amishra/snipe) (TypeScript / Expo /
Firebase), signal source = Firebase Cloud Functions error logs.

## Pipeline

```
signal ─► monitoring-agent ─► Incident
                                 │
                          triage-agent ─► Ticket ──(not fixable / tier too high)──► halted, recorded
                                 │ fixable
                        engineering-agent ─► Report     (branch autofix/incident-<id>;
                                 │                       reproduction test FIRST, then minimal fix)
                         validation-agent ─► ValidationResult   (independent re-check)
                                 │
                          reporter-agent ─► draft PR    (what broke / what changed / how verified)
```

Every handoff is a pydantic-validated JSON document (`src/autofix/schema.py`),
and the orchestrator persists a `PipelineRun` after each transition, so a
crash mid-pipeline never loses an incident — `autofix resume <run_id>`
continues exactly where it stopped.

## Ground rules

1. **Reproduction-first is mandatory.** No fix without a failing test proving
   the bug exists — enforced structurally in the `Report` model, not just by
   prompt.
2. **Minimum tool access per agent.** Triage and validation cannot write code;
   monitoring cannot touch git; reporter can open PRs but not merge.
3. **Nothing merges or deploys.** Every run ends at "draft PR opened".
4. **Confidence and open questions are first-class output.** "I'm not sure
   this covers edge case X" beats an overconfident diff.

## Layout

```
.claude/agents/          # subagent definitions (scoped tools each)
.claude/commands/        # /run-pipeline — manual trigger for development
src/autofix/schema.py    # Incident, Ticket, Report, ValidationResult — THE contract
src/autofix/pipeline.py  # state machine chaining the agents
src/autofix/state.py     # atomic PipelineRun persistence + resume
src/autofix/agents.py    # spawns claude -p per agent, scoped tools, JSON handoff
src/autofix/config.py    # validated per-project manifest loading
src/autofix/cli.py       # `autofix run` / `autofix resume`
src/autofix/ingestion/   # future in-process receivers (sentry poller, log tailer)
src/autofix/adapters/    # signals/ per pull-mode source; deploy_targets/ is a Phase 2 stub
infra/dispatcher/        # firebase push-mode adapter: Pub/Sub-triggered Cloud Function
.github/workflows/       # autofix.yml — the production runner (repository_dispatch)
config/                  # per-project manifests (project.example.yaml is the template)
scripts/                 # deploy_dispatcher.sh — manifest → dispatcher env → deploy
tests/
```

## Setup & commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

.venv/bin/pytest                       # schema + state-machine tests
.venv/bin/autofix run --project snipe \
    --payload tests/fixtures/raw-firebase-error.json \
    --repo-root /path/to/snipe         # full pipeline against one incident
.venv/bin/autofix resume <run_id>      # continue a crashed run
```

Requires the `claude` CLI on PATH (agents run headless via `claude -p`) and a
GitHub PAT in `$AUTOFIX_GITHUB_TOKEN` for the reporter to open draft PRs.

## Production deployment (event-driven, serverless)

No always-on server. GCP pushes errors out; GitHub Actions is the compute:

```
Cloud Function ERROR log (snipe-a8330)
  → Cloud Logging sink → Pub/Sub topic `autofix-errors`
  → dispatcher Cloud Function (infra/dispatcher/ — Firebase codebase "autofix",
    deployed into the target's GCP project)
      · Firestore ledger autofix_incidents/{fingerprint}: dedup, occurrence
        count, min_occurrences gate, cooldown between re-dispatches
  → GitHub repository_dispatch (event_type: autofix-incident) to this repo
  → .github/workflows/autofix.yml → `autofix run` → draft PR on the target
```

Two fine-grained PATs, least privilege each way:
- **dispatch PAT** (GCP Secret Manager, `AUTOFIX_DISPATCH_TOKEN`): this repo
  only, Contents r/w — lets the dispatcher fire `repository_dispatch`.
- **`AUTOFIX_GITHUB_TOKEN`** (Actions secret): target repo only, Contents +
  Pull requests r/w — lets the workflow clone, push fix branches, open PRs.
  Plus `ANTHROPIC_API_KEY` as an Actions secret for the agents.

Dispatcher policy values (`min_occurrences`, `cooldown_hours`, GCP project)
come from `config/<project>.yaml` at deploy time via
`scripts/deploy_dispatcher.sh` — see `infra/dispatcher/README.md` for the
one-time GCP setup and the incident-ledger runbook. Manual test:
`gh workflow run autofix.yml` (uses the repo fixture as payload).

Known Phase 1 limitation: `autofix resume` doesn't work across ephemeral
Actions runners — the state artifact is forensics; re-run instead.

## Status

- [x] Step 1 — scaffold
- [x] Step 2 — shared schema
- [x] Step 3 — subagents
- [x] Step 4 — orchestrator + /run-pipeline
- [x] Step 5 — event-driven ingestion (sink → Pub/Sub → dispatcher →
      repository_dispatch) + GitHub Actions deployment
- [ ] Phase 2 (future, stubbed): auto-deploy / auto-merge
