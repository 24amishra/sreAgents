"""Signal receivers — the entry points that feed the pipeline.

Push-mode sources don't live here at all: for firebase the ingestion path is
out-of-process — Cloud Logging sink -> Pub/Sub -> ``infra/dispatcher/``
(a small Cloud Function deployed into the target's GCP project) -> GitHub
``repository_dispatch`` -> ``.github/workflows/autofix.yml``, which invokes
``autofix run`` with the raw LogEntry as the payload. Normalization still
belongs solely to the monitoring-agent.

This package remains the home for future *in-process* receivers (e.g. a
sentry poller or log-file tailer) that call ``pipeline.ingest`` directly.
"""
