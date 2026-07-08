# Autofix

Self-correcting maintenance layer for side projects. Watches production
signals, decides whether an issue is auto-fixable, has a coding agent produce
and validate a fix on an isolated branch, and opens a **draft PR** with a full
report. A human reviews and merges every PR.

**Phase 1 scope (current): detect → triage → fix on a branch → validate → open PR.**
No auto-deploy. No auto-merge. Deploy targets are stubbed in
`src/adapters/deploy-targets/` as a documented future phase.

First integration: [Snipe](https://github.com/24amishra/snipe) (TypeScript /
Expo / Firebase), signal source = Firebase Cloud Functions error logs,
pipeline runtime = GitHub Actions.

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

Every handoff is a typed, zod-validated JSON document (`src/schema/`), and the
orchestrator persists a `PipelineRun` after each transition, so a crash
mid-pipeline never loses an incident.

## Ground rules

1. **Reproduction-first is mandatory.** No fix without a failing test proving
   the bug exists — enforced structurally in `ReportSchema`, not just by prompt.
2. **Minimum tool access per agent.** Triage and validation cannot write code;
   monitoring cannot touch git; reporter can open PRs but not merge.
3. **Nothing merges or deploys.** Every run ends at "draft PR opened".
4. **Confidence and open questions are first-class output.** "I'm not sure
   this covers edge case X" beats an overconfident diff.

## Layout

```
.claude/agents/       # subagent definitions (scoped tools each)
.claude/commands/     # /run-pipeline — manual trigger for development
src/schema/           # Incident, Ticket, Report, ValidationResult — THE contract
src/ingestion/        # webhook/poll receivers, normalize to Incident
src/orchestrator/     # state machine chaining the agents, persists PipelineRun
src/adapters/signals/ # one file per signal source
src/adapters/deploy-targets/  # Phase 2 stub — intentionally empty
config/               # per-project manifests (project.example.yaml is the template)
tests/
```

## Commands

```bash
npm install
npm test          # schema contract tests
npm run typecheck
```

## Status

- [x] Step 1 — scaffold
- [x] Step 2 — shared schema (awaiting review)
- [ ] Step 3 — subagents
- [ ] Step 4 — orchestrator + /run-pipeline
- [ ] Step 5 — snipe.yaml manifest + GitHub Actions wiring
- [ ] Phase 2 (future, stubbed): auto-deploy / auto-merge
