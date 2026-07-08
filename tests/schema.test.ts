import { describe, expect, it } from "vitest";
import {
  IncidentSchema,
  PipelineRunSchema,
  ReportSchema,
  TicketSchema,
  ValidationResultSchema,
  type Incident,
} from "../src/schema/index.js";

const incident: Incident = {
  id: "snipe-fb-3f9a1c",
  project_id: "snipe",
  source: "firebase",
  signal_type: "cloud-function-error",
  raw_payload: {
    message: "TypeError: Cannot read properties of undefined (reading 'totalScore')",
    function: "awardDailyWinners",
  },
  first_seen: "2026-07-07T17:03:00.000Z",
  occurrence_count: 4,
  severity_guess: "high",
};

describe("schema contract", () => {
  it("round-trips a full happy-path handoff chain", () => {
    expect(IncidentSchema.parse(incident)).toEqual(incident);

    const ticket = TicketSchema.parse({
      incident,
      fixable: true,
      tier: 0,
      confidence: 0.9,
      reasoning: "Matches undefined-property-read pattern; likely missing null guard.",
      matched_pattern: "undefined-property-read",
    });

    const report = ReportSchema.parse({
      incident_id: incident.id,
      branch: `autofix/incident-${incident.id}`,
      fix_attempted: true,
      diff_summary: "Guard against missing leaderboard entry in awardDailyWinners.",
      files_changed: ["functions/src/index.ts"],
      reproduction_test: {
        path: "functions/src/__tests__/awardDailyWinners.test.ts",
        failed_before_fix: true,
        passes_after_fix: true,
      },
      test_suite: { command: "npx vitest run", passed: true, output_tail: "12 passed" },
      open_questions: ["Does an empty group ever reach this code path?"],
      confidence: 0.85,
    });

    const validation = ValidationResultSchema.parse({
      incident_id: incident.id,
      branch: report.branch,
      passed: true,
      checks: [
        { name: "full-suite-rerun", passed: true, evidence: "npx vitest run → 12 passed" },
        {
          name: "original-failure-simulated",
          passed: true,
          evidence: "invoked awardDailyWinners with missing entry → no throw",
        },
      ],
      failure_reason: null,
    });

    const run = PipelineRunSchema.parse({
      run_id: "run-001",
      status: "pr_opened",
      incident,
      ticket,
      report,
      validation,
      pr_url: "https://github.com/24amishra/snipe/pull/1",
      halt_reason: null,
      updated_at: "2026-07-07T17:10:00.000Z",
    });
    expect(run.status).toBe("pr_opened");
  });

  it("rejects a fix without a reproduction test that failed before the fix", () => {
    const noRepro = ReportSchema.safeParse({
      incident_id: incident.id,
      branch: `autofix/incident-${incident.id}`,
      fix_attempted: true,
      diff_summary: "Fixed it, trust me.",
      files_changed: ["functions/src/index.ts"],
      reproduction_test: null,
      test_suite: { command: "npx vitest run", passed: true, output_tail: "12 passed" },
      open_questions: [],
      confidence: 0.99,
    });
    expect(noRepro.success).toBe(false);

    const reproNeverFailed = ReportSchema.safeParse({
      incident_id: incident.id,
      branch: `autofix/incident-${incident.id}`,
      fix_attempted: true,
      diff_summary: "Guard added.",
      files_changed: ["functions/src/index.ts"],
      reproduction_test: {
        path: "functions/src/__tests__/awardDailyWinners.test.ts",
        failed_before_fix: false,
        passes_after_fix: true,
      },
      test_suite: { command: "npx vitest run", passed: true, output_tail: "12 passed" },
      open_questions: [],
      confidence: 0.9,
    });
    expect(reproNeverFailed.success).toBe(false);
  });

  it("accepts a could-not-reproduce report with no fix", () => {
    const honest = ReportSchema.parse({
      incident_id: incident.id,
      branch: `autofix/incident-${incident.id}`,
      fix_attempted: false,
      diff_summary: "No changes made: could not reproduce the failure locally.",
      files_changed: [],
      reproduction_test: null,
      test_suite: null,
      open_questions: ["Failure may depend on production Firestore state."],
      confidence: 0.2,
    });
    expect(honest.fix_attempted).toBe(false);
  });

  it("rejects a failed validation with no failure_reason", () => {
    const result = ValidationResultSchema.safeParse({
      incident_id: incident.id,
      branch: "autofix/incident-x",
      passed: false,
      checks: [{ name: "full-suite-rerun", passed: false, evidence: "2 failed" }],
      failure_reason: null,
    });
    expect(result.success).toBe(false);
  });
});
