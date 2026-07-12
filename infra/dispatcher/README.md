# Autofix dispatcher

The out-of-process firebase signal adapter: a Pub/Sub-triggered Cloud
Function deployed **into the target project's GCP project** (Firebase
codebase `autofix`, so the target's own `firebase deploy --only functions`
never touches it). It turns error logs into GitHub `repository_dispatch`
events that run `.github/workflows/autofix.yml`.

```
Cloud Function ERROR log
  → Cloud Logging sink `autofix-errors-sink` (severity>=ERROR, function
    resources, excludes this dispatcher — first line of the self-loop guard)
  → Pub/Sub topic `autofix-errors`
  → autofixDispatcher (this function)
      · fingerprint = sha256(project|firebase|cloud-function-error|normalized msg)[:12]
      · Firestore ledger autofix_incidents/{fingerprint}: occurrence count + status
      · gate: count >= MIN_OCCURRENCES and not in cooldown
  → POST repository_dispatch (event_type autofix-incident) to $DISPATCH_REPO
```

## Ledger lifecycle — `autofix_incidents/{fingerprint}`

| status | meaning |
|---|---|
| `open` | counting occurrences, below threshold |
| `dispatched` | workflow triggered; re-dispatches only after `COOLDOWN_HOURS` |
| `dispatch_failed` | GitHub POST failed; next occurrence retries immediately |
| `muted` | set manually in the console — counts, never dispatches |

**Mute an incident:** set `status: "muted"` on the doc in the Firebase
console. **Re-arm early:** set `status: "open"` (or delete the doc).
There is no GitHub→Firestore callback; the cooldown is the re-dispatch policy.

## Config

Never hardcoded. `MIN_OCCURRENCES`, `COOLDOWN_HOURS`,
`MAX_DISPATCHES_PER_DAY`, `AUTOFIX_PROJECT_ID` are generated into
`.env.<gcp_project>` (gitignored) from `config/<project>.yaml` by
`scripts/deploy_dispatcher.sh`. `DISPATCH_REPO`
lives in the committed `.env` (a property of the autofix deployment itself).
The GitHub PAT is the Secret Manager secret `AUTOFIX_DISPATCH_TOKEN`
(fine-grained, Contents: read/write on the dispatch repo only).

## One-time GCP setup

```bash
gcloud config set project snipe-a8330
gcloud services enable pubsub.googleapis.com cloudfunctions.googleapis.com \
  run.googleapis.com eventarc.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com

gcloud pubsub topics create autofix-errors

gcloud logging sinks create autofix-errors-sink \
  pubsub.googleapis.com/projects/snipe-a8330/topics/autofix-errors \
  --log-filter='severity>=ERROR AND (resource.type="cloud_function" OR resource.type="cloud_run_revision") AND resource.labels.service_name!="autofixdispatcher"'

# the sink writes with its own service identity — let it publish:
WRITER=$(gcloud logging sinks describe autofix-errors-sink --format='value(writerIdentity)')
gcloud pubsub topics add-iam-policy-binding autofix-errors \
  --member="$WRITER" --role=roles/pubsub.publisher

# dispatch PAT into Secret Manager (prompts for the value):
cd infra/dispatcher && firebase functions:secrets:set AUTOFIX_DISPATCH_TOKEN --project snipe-a8330
```

## Deploy

```bash
scripts/deploy_dispatcher.sh snipe     # from the repo root
```

## Test

```bash
cd infra/dispatcher/functions && npm test          # pure-logic suite

# stage test without real errors — publish the fixture straight to the topic:
gcloud pubsub topics publish autofix-errors \
  --message "$(cat tests/fixtures/raw-firebase-error-v2.json)"
# 1st publish: ledger doc appears, status open, no workflow run
# 2nd publish: status dispatched, Actions run fires
# 3rd publish: count increments, no new run (cooldown)
```

## Notes

- Self-loop guard is doubled: the sink filter excludes the dispatcher's
  service name AND `index.js` drops its own entries.
- The handler never throws (`retry: false`): a Pub/Sub redelivery would
  double-count occurrences. Failures land in the ledger as `dispatch_failed`.
- `client_payload` is capped (~64KB by GitHub): messages are truncated to
  8KB, front-loaded so the throw site survives.
- Error-storm guardrail: at most `max_dispatches_per_day` runs per UTC day
  across ALL fingerprints (ledger doc `autofix_meta/dispatch_budget`). Over
  budget, incidents keep counting and fire after the day rolls over. Each
  run also has a hard 60-minute timeout in the workflow, and GitHub's
  default $0 Actions spending limit means exhausted free minutes fail jobs
  rather than bill.
