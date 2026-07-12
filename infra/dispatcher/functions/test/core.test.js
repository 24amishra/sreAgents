"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const core = require("../core");

const FIXTURES = path.join(__dirname, "..", "..", "..", "..", "tests", "fixtures");
const v1Entry = JSON.parse(fs.readFileSync(path.join(FIXTURES, "raw-firebase-error.json"), "utf8"));
const v2Entry = JSON.parse(fs.readFileSync(path.join(FIXTURES, "raw-firebase-error-v2.json"), "utf8"));

// ---- extractError -----------------------------------------------------------

test("extractError handles v1 cloud_function/textPayload entries", () => {
  const { functionName, message } = core.extractError(v1Entry);
  assert.equal(functionName, "awardDailyWinners");
  assert.match(message, /Cannot read properties of undefined/);
});

test("extractError handles v2 cloud_run_revision/jsonPayload entries", () => {
  const { functionName, message } = core.extractError(v2Entry);
  assert.equal(functionName, "awarddailywinners");
  assert.match(message, /Cannot read properties of undefined/);
});

test("extractError falls back to stringified jsonPayload without message", () => {
  const { message } = core.extractError({
    resource: { labels: { service_name: "x" } },
    jsonPayload: { error: "boom" },
  });
  assert.match(message, /boom/);
});

// ---- normalizeMessage -------------------------------------------------------

test("normalizeMessage strips volatile values and collapses whitespace", () => {
  const noisy =
    "Error at 2026-07-10T16:00:03.412Z req 550e8400-e29b-41d4-a716-446655440000\n" +
    "  addr 0xDEADBEEF user 1234567890\n  boom";
  assert.equal(
    core.normalizeMessage(noisy),
    "Error at <ts> req <uuid> addr <addr> user <n> boom"
  );
});

test("normalizeMessage is stable across recurrences of the same error", () => {
  const a = core.normalizeMessage("boom at 2026-07-10T16:00:03.412Z id 99999");
  const b = core.normalizeMessage("boom at 2026-07-11T02:14:59.001Z id 12345");
  assert.equal(a, b);
});

test("normalizeMessage truncates to 8KB keeping the front of the stack", () => {
  const long = "TypeError: boom" + " x".repeat(10000);
  const out = core.normalizeMessage(long);
  assert.ok(out.length <= core.MAX_MESSAGE_CHARS);
  assert.ok(out.startsWith("TypeError: boom"));
});

// ---- fingerprint ------------------------------------------------------------

// Golden vector: pins the JS recipe to the monitoring-agent's shell recipe
// (.claude/agents/monitoring-agent.md). Cross-check:
//   printf '%s' "snipe|firebase|cloud-function-error|<normalized>" | shasum -a 256
test("fingerprint matches the monitoring-agent shasum recipe", () => {
  const normalized = core.normalizeMessage(v1Entry.textPayload);
  assert.equal(
    normalized,
    "TypeError: Cannot read properties of undefined (reading 'totalScore') " +
      "at awardDailyWinners (/workspace/src/index.ts:142:31) " +
      "at processTicksAndRejections (node:internal/process/task_queues:95:5)"
  );
  assert.equal(core.fingerprint("snipe", normalized), "snipe-206ae5e57654");
});

test("v1 and v2 shapes of the same error share one fingerprint", () => {
  const n1 = core.normalizeMessage(core.extractError(v1Entry).message);
  const n2 = core.normalizeMessage(core.extractError(v2Entry).message);
  assert.equal(core.fingerprint("snipe", n1), core.fingerprint("snipe", n2));
});

// ---- decide -----------------------------------------------------------------

const POLICY = { minOccurrences: 2, cooldownHours: 24 };
const NOW = Date.parse("2026-07-11T12:00:00Z");
const hoursAgo = (h) => new Date(NOW - h * 3600 * 1000).toISOString();

test("decide: below threshold counts only", () => {
  const doc = { status: "open", occurrence_count: 1, dispatched_at: null };
  assert.equal(core.decide(doc, NOW, POLICY), "count_only");
});

test("decide: open at threshold dispatches", () => {
  const doc = { status: "open", occurrence_count: 2, dispatched_at: null };
  assert.equal(core.decide(doc, NOW, POLICY), "dispatch");
});

test("decide: dispatched within cooldown counts only", () => {
  const doc = { status: "dispatched", occurrence_count: 5, dispatched_at: hoursAgo(2) };
  assert.equal(core.decide(doc, NOW, POLICY), "count_only");
});

test("decide: dispatched past cooldown re-dispatches", () => {
  const doc = { status: "dispatched", occurrence_count: 9, dispatched_at: hoursAgo(25) };
  assert.equal(core.decide(doc, NOW, POLICY), "dispatch");
});

test("decide: dispatch_failed retries immediately once at threshold", () => {
  const doc = { status: "dispatch_failed", occurrence_count: 3, dispatched_at: hoursAgo(1) };
  assert.equal(core.decide(doc, NOW, POLICY), "dispatch");
});

test("decide: muted never dispatches", () => {
  const doc = { status: "muted", occurrence_count: 50, dispatched_at: null };
  assert.equal(core.decide(doc, NOW, POLICY), "skip");
});

// ---- spendDailyBudget -------------------------------------------------------

test("spendDailyBudget: fresh day starts at zero and allows", () => {
  const { allowed, doc } = core.spendDailyBudget(null, "2026-07-12", 10);
  assert.equal(allowed, true);
  assert.deepEqual(doc, { date: "2026-07-12", dispatched: 1 });
});

test("spendDailyBudget: denies once the cap is reached", () => {
  const { allowed, doc } = core.spendDailyBudget(
    { date: "2026-07-12", dispatched: 10 },
    "2026-07-12",
    10
  );
  assert.equal(allowed, false);
  assert.equal(doc.dispatched, 10);
});

test("spendDailyBudget: a new UTC day resets the counter", () => {
  const { allowed, doc } = core.spendDailyBudget(
    { date: "2026-07-11", dispatched: 10 },
    "2026-07-12",
    10
  );
  assert.equal(allowed, true);
  assert.deepEqual(doc, { date: "2026-07-12", dispatched: 1 });
});

// ---- truncateLogEntry -------------------------------------------------------

test("truncateLogEntry caps huge payload messages, preserves the rest", () => {
  const entry = {
    ...v2Entry,
    jsonPayload: { message: "boom" + " y".repeat(20000) },
  };
  const out = core.truncateLogEntry(entry);
  assert.ok(out.jsonPayload.message.length <= core.MAX_MESSAGE_CHARS);
  assert.equal(out.resource.labels.service_name, "awarddailywinners");
  // original untouched
  assert.ok(entry.jsonPayload.message.length > core.MAX_MESSAGE_CHARS);
});
