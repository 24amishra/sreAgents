/**
 * Shared schema — the single source of truth for every handoff in the pipeline.
 *
 *   monitoring-agent   produces  Incident
 *   triage-agent       produces  Ticket            (Incident + classification)
 *   engineering-agent  produces  Report            (only if ticket.fixable)
 *   validation-agent   produces  ValidationResult  (independent re-check)
 *   reporter-agent     consumes  all of the above, opens the draft PR
 *
 * The orchestrator wraps everything in a PipelineRun and persists it after
 * every transition, so a crash mid-pipeline never loses an incident.
 *
 * Zod schemas are the runtime contract (agent output is JSON and gets parsed
 * at every handoff); the inferred types are the compile-time contract.
 */
import { z } from "zod";

// ---------------------------------------------------------------------------
// Incident — a raw signal, normalized. Produced by monitoring-agent, which
// does ingestion ONLY: no classification, no diagnosis, no code access.
// ---------------------------------------------------------------------------

export const SignalSourceSchema = z.enum([
  "firebase", // Cloud Functions error logs / Crashlytics — first source wired up
  "sentry",
  "generic-webhook",
  "log-file",
]);
export type SignalSource = z.infer<typeof SignalSourceSchema>;

export const SeveritySchema = z.enum(["low", "medium", "high", "critical"]);
export type Severity = z.infer<typeof SeveritySchema>;

export const IncidentSchema = z.object({
  /** Stable fingerprint hash (project + source + error signature) so repeat occurrences dedupe. */
  id: z.string().min(1),
  /** Matches `project.id` in the target's config/<project>.yaml manifest. */
  project_id: z.string().min(1),
  source: SignalSourceSchema,
  /** Source-specific kind, e.g. "cloud-function-error", "crashlytics-crash", "log-anomaly". */
  signal_type: z.string().min(1),
  /** The original signal, untouched — audit trail and input for triage/repro. */
  raw_payload: z.unknown(),
  first_seen: z.string().datetime(),
  occurrence_count: z.number().int().min(1),
  /** Monitoring's rough guess only — triage-agent owns the real classification. */
  severity_guess: SeveritySchema,
});
export type Incident = z.infer<typeof IncidentSchema>;

// ---------------------------------------------------------------------------
// Ticket — Incident + triage classification. Produced by triage-agent, which
// decides but never writes code and never invokes other agents' tools.
// ---------------------------------------------------------------------------

/**
 * Fix tiers:
 *   0 — mechanical: missing null guard, typo, obvious off-by-one. ~One line.
 *   1 — localized logic bug: confined to one function/file.
 *   2 — cross-module: multiple files or a shared type change.
 *   3 — architectural / security-sensitive / data-model. NEVER auto-fixed.
 *
 * The per-project manifest sets `max_auto_fix_tier` (Phase 1 default: 1).
 * Tickets above it are recorded for the human but skip the engineering-agent.
 */
export const TierSchema = z.union([
  z.literal(0),
  z.literal(1),
  z.literal(2),
  z.literal(3),
]);
export type Tier = z.infer<typeof TierSchema>;

export const TicketSchema = z.object({
  incident: IncidentSchema,
  /** Is this plausibly fixable by a code change (vs. noise, infra, or config)? */
  fixable: z.boolean(),
  tier: TierSchema,
  /** 0–1. Low confidence + fixable still goes to engineering; confidence is surfaced in the PR. */
  confidence: z.number().min(0).max(1),
  /** Why triage decided what it decided — shown verbatim in the PR body. */
  reasoning: z.string().min(1),
  /** Pattern-library id when a deterministic rule made the call; null when LLM judgment did. */
  matched_pattern: z.string().nullable(),
});
export type Ticket = z.infer<typeof TicketSchema>;

// ---------------------------------------------------------------------------
// Report — what the engineering-agent actually did on its branch.
// Reproduction-first is enforced structurally: a Report with a fix but
// no reproduction test that failed before the fix is invalid by contract.
// ---------------------------------------------------------------------------

export const TestSuiteResultSchema = z.object({
  /** Exact command run, from the project manifest's `test.command`. */
  command: z.string(),
  passed: z.boolean(),
  /** Last ~50 lines of runner output — enough evidence without a full log dump. */
  output_tail: z.string(),
});
export type TestSuiteResult = z.infer<typeof TestSuiteResultSchema>;

export const ReproductionTestSchema = z.object({
  /** Path of the new test file (or file containing the new case). */
  path: z.string().min(1),
  /** MUST be true — proves the test demonstrates the bug. Checked by refine(). */
  failed_before_fix: z.boolean(),
  passes_after_fix: z.boolean(),
});
export type ReproductionTest = z.infer<typeof ReproductionTestSchema>;

export const ReportSchema = z
  .object({
    incident_id: z.string().min(1),
    /** Always `autofix/incident-<id>`. The engineering-agent never touches any other branch. */
    branch: z.string().min(1),
    /** false = could not reproduce the bug; agent stopped rather than guessing at a fix. */
    fix_attempted: z.boolean(),
    diff_summary: z.string().min(1),
    files_changed: z.array(z.string()),
    /** null only when fix_attempted is false. */
    reproduction_test: ReproductionTestSchema.nullable(),
    /** Full-suite result after the fix. null only when fix_attempted is false. */
    test_suite: TestSuiteResultSchema.nullable(),
    /** First-class output: anything the agent is unsure about, e.g. uncovered edge cases. */
    open_questions: z.array(z.string()),
    confidence: z.number().min(0).max(1),
  })
  .refine(
    (r) =>
      !r.fix_attempted ||
      (r.reproduction_test !== null && r.reproduction_test.failed_before_fix),
    {
      message:
        "reproduction-first violated: a fix requires a reproduction test that failed before the fix",
    },
  )
  .refine((r) => !r.fix_attempted || r.test_suite !== null, {
    message: "a fix requires a full test-suite run",
  });
export type Report = z.infer<typeof ReportSchema>;

// ---------------------------------------------------------------------------
// ValidationResult — independent verification by validation-agent, which
// never modifies code and never grades its own homework (it didn't write any).
// ---------------------------------------------------------------------------

export const ValidationCheckSchema = z.object({
  /** e.g. "full-suite-rerun", "reproduction-test-replay", "original-failure-simulated". */
  name: z.string().min(1),
  passed: z.boolean(),
  /** Command run + output excerpt — concrete evidence, not an assertion. */
  evidence: z.string().min(1),
});
export type ValidationCheck = z.infer<typeof ValidationCheckSchema>;

export const ValidationResultSchema = z
  .object({
    incident_id: z.string().min(1),
    branch: z.string().min(1),
    passed: z.boolean(),
    checks: z.array(ValidationCheckSchema).min(1),
    /** Required when passed is false: why — validation reports, it never fixes the fix. */
    failure_reason: z.string().nullable(),
  })
  .refine((v) => v.passed || v.failure_reason !== null, {
    message: "a failed validation must say why it failed",
  });
export type ValidationResult = z.infer<typeof ValidationResultSchema>;

// ---------------------------------------------------------------------------
// PipelineRun — the orchestrator's envelope. Persisted to disk after every
// state transition so a crash mid-pipeline loses nothing.
// ---------------------------------------------------------------------------

export const PipelineStatusSchema = z.enum([
  "ingested", //      Incident normalized, awaiting triage
  "triaged", //       Ticket produced
  "fix_attempted", // engineering-agent finished (successfully or not) — Report present
  "validated", //     validation-agent finished — ValidationResult present
  "pr_opened", //     draft PR created; terminal success state for Phase 1
  "halted", //        pipeline stopped early — halt_reason says why
]);
export type PipelineStatus = z.infer<typeof PipelineStatusSchema>;

export const PipelineRunSchema = z.object({
  run_id: z.string().min(1),
  status: PipelineStatusSchema,
  incident: IncidentSchema,
  ticket: TicketSchema.nullable(),
  report: ReportSchema.nullable(),
  validation: ValidationResultSchema.nullable(),
  /** Set only in the pr_opened state. Always a DRAFT PR — merging is the human's job. */
  pr_url: z.string().url().nullable(),
  /** e.g. "triage: not fixable (noise)", "tier 3 exceeds max_auto_fix_tier", "could not reproduce". */
  halt_reason: z.string().nullable(),
  updated_at: z.string().datetime(),
});
export type PipelineRun = z.infer<typeof PipelineRunSchema>;
