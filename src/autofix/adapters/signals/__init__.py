"""One adapter per signal source (firebase.py, sentry.py, generic_webhook.py).

An adapter's only job is fetching raw payloads from its source and handing
them to the pipeline — normalization belongs to the monitoring-agent, and
project specifics (which functions to watch, poll cadence, occurrence
thresholds) come from config/<project>.yaml, never hardcoded here.
"""
