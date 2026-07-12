"""One adapter per *pull-mode* signal source (sentry.py, log_file.py, ...).

An adapter's only job is fetching raw payloads from its source and handing
them to the pipeline — normalization belongs to the monitoring-agent, and
project specifics (poll cadence, occurrence thresholds) come from
config/<project>.yaml, never hardcoded here.

firebase deliberately has no module here: it is push-mode, and its adapter
is out-of-process — the dispatcher Cloud Function in ``infra/dispatcher/``
plus the GitHub Actions workflow together play the adapter role (fetch raw
payload, hand to ``autofix run``).
"""
