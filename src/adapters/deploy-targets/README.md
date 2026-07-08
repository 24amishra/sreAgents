# deploy-targets — Phase 2 stub (intentionally empty)

Phase 1 ends at "draft PR opened, awaiting human review". Nothing in this
codebase deploys or merges anything.

Planned for Phase 2, **only after PR quality has earned trust**:
- adapters per deploy target (Vercel, Firebase Hosting, EAS) mirroring the
  `src/adapters/signals/` pattern — one file per target, config-driven
- post-merge deploy verification (re-check the original signal went quiet)
- rollback hook if the signal reappears within a watch window

Do not implement any of this in Phase 1.
