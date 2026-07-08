"""Autofix — self-correcting maintenance pipeline.

Phase 1 scope: detect -> triage -> fix on an isolated branch -> validate ->
open a draft PR. Nothing merges, nothing deploys; a human reviews every PR.
"""
