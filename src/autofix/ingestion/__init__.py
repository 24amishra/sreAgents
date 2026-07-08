"""Signal receivers — the webhook/poll entry points that feed the pipeline.

Phase 1: the Firebase poller (scheduled ``gcloud logging read`` / Admin SDK
pull) lands here, invoking ``pipeline.ingest`` per new error group. Each
receiver normalizes nothing itself — it hands the raw payload to the
monitoring-agent, which owns normalization.
"""
