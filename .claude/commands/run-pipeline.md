---
description: Run the full Autofix pipeline against one incident (manual/dev trigger)
argument-hint: run --project <id> --payload <file> | resume <run_id>
allowed-tools: Bash(.venv/bin/autofix:*), Read
---

Run the Autofix pipeline end-to-end from the autofix directory:

1. Execute: `.venv/bin/autofix $ARGUMENTS`
   (If no arguments were given, use the bundled test incident:
   `.venv/bin/autofix run --project snipe --payload tests/fixtures/raw-firebase-error.json --repo-root ..`)
2. Read the resulting `state/<run_id>.json` file.
3. Summarize for the user, in this order:
   - final status
   - if halted: the halt_reason and which stage halted it
   - if pr_opened: the PR URL
   - triage classification (tier, confidence, matched pattern, reasoning)
   - if a fix was attempted: diff summary, reproduction test path, and every
     open question and validation check verbatim — do not editorialize or
     soften them.

Do not modify any code, re-run failed stages, or attempt to fix anything the
pipeline reported — this command observes and reports only.
