"use strict";
// Pure logic for the dispatcher — no GCP imports so `node --test` runs cold.
// The fingerprint recipe mirrors .claude/agents/monitoring-agent.md; the
// golden-vector test in test/core.test.js pins the two against drift.

const crypto = require("node:crypto");

const SOURCE = "firebase";
const SIGNAL_TYPE = "cloud-function-error";
const MAX_MESSAGE_CHARS = 8 * 1024;

/** Pull function name + error message out of a Cloud Logging LogEntry,
 * handling both v1 (cloud_function / textPayload) and v2 (cloud_run_revision
 * / jsonPayload) shapes. */
function extractError(logEntry) {
  const labels = (logEntry.resource && logEntry.resource.labels) || {};
  const functionName = labels.function_name || labels.service_name || "unknown";
  let message;
  if (typeof logEntry.textPayload === "string") {
    message = logEntry.textPayload;
  } else if (logEntry.jsonPayload && typeof logEntry.jsonPayload.message === "string") {
    message = logEntry.jsonPayload.message;
  } else if (logEntry.jsonPayload) {
    message = JSON.stringify(logEntry.jsonPayload);
  } else {
    message = JSON.stringify(logEntry);
  }
  return { functionName, message };
}

/** Strip volatile values (timestamps, uuids, addresses, long ids) so
 * identical recurring errors normalize to the same string. Stack traces are
 * front-loaded, so truncation keeps the throw site. */
function normalizeMessage(message) {
  return message
    .slice(0, MAX_MESSAGE_CHARS)
    .replace(/\d{4}-\d{2}-\d{2}[T ][0-9:.]+Z?/g, "<ts>")
    .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, "<uuid>")
    .replace(/0x[0-9a-f]+/gi, "<addr>")
    .replace(/\b\d{5,}\b/g, "<n>")
    .replace(/\s+/g, " ")
    .trim();
}

function fingerprint(projectId, normalizedMessage) {
  const digest = crypto
    .createHash("sha256")
    .update(`${projectId}|${SOURCE}|${SIGNAL_TYPE}|${normalizedMessage}`)
    .digest("hex");
  return `${projectId}-${digest.slice(0, 12)}`;
}

/** Ledger policy. `doc` is the incident doc with occurrence_count already
 * including the occurrence being processed. Returns "dispatch" | "count_only"
 * | "skip". Lifecycle: open -> dispatched (re-dispatch after cooldown);
 * dispatch_failed retries immediately; muted counts but never fires. */
function decide(doc, nowMs, { minOccurrences, cooldownHours }) {
  if (doc.status === "muted") return "skip";
  if (doc.occurrence_count < minOccurrences) return "count_only";
  if (doc.status === "dispatch_failed") return "dispatch";
  if (doc.status === "dispatched") {
    const dispatchedAt = doc.dispatched_at ? Date.parse(doc.dispatched_at) : 0;
    const cooldownMs = cooldownHours * 60 * 60 * 1000;
    return nowMs - dispatchedAt >= cooldownMs ? "dispatch" : "count_only";
  }
  return "dispatch";
}

/** Error-storm guardrail: at most maxPerDay dispatches per UTC day across ALL
 * fingerprints (every dispatch spends Actions minutes + API credits). Takes
 * the budget doc (or null) and returns the updated doc plus whether this
 * dispatch fits. A stale date means a new day: the counter resets. */
function spendDailyBudget(budgetDoc, todayUtc, maxPerDay) {
  const doc =
    budgetDoc && budgetDoc.date === todayUtc
      ? { ...budgetDoc }
      : { date: todayUtc, dispatched: 0 };
  if (doc.dispatched >= maxPerDay) return { allowed: false, doc };
  doc.dispatched += 1;
  return { allowed: true, doc };
}

/** Shrink a LogEntry for the repository_dispatch client_payload (GitHub caps
 * the body around 64KB). Only the message fields can be huge. */
function truncateLogEntry(logEntry) {
  const copy = JSON.parse(JSON.stringify(logEntry));
  if (typeof copy.textPayload === "string") {
    copy.textPayload = copy.textPayload.slice(0, MAX_MESSAGE_CHARS);
  }
  if (copy.jsonPayload && typeof copy.jsonPayload.message === "string") {
    copy.jsonPayload.message = copy.jsonPayload.message.slice(0, MAX_MESSAGE_CHARS);
  }
  return copy;
}

module.exports = {
  SOURCE,
  SIGNAL_TYPE,
  MAX_MESSAGE_CHARS,
  extractError,
  normalizeMessage,
  fingerprint,
  decide,
  spendDailyBudget,
  truncateLogEntry,
};
