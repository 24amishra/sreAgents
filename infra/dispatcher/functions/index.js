"use strict";
// Pub/Sub-triggered dispatcher: Cloud Logging sink -> topic autofix-errors ->
// here -> Firestore ledger (autofix_incidents/{fingerprint}) -> GitHub
// repository_dispatch. Counting and gating only — normalization into an
// Incident belongs to the monitoring-agent downstream.
//
// Config comes from env, generated at deploy time from config/<project>.yaml
// by scripts/deploy_dispatcher.sh — never hardcoded here.

const { onMessagePublished } = require("firebase-functions/v2/pubsub");
const { defineSecret } = require("firebase-functions/params");
const logger = require("firebase-functions/logger");
const { initializeApp } = require("firebase-admin/app");
const { getFirestore } = require("firebase-admin/firestore");
const core = require("./core");

initializeApp();
const dispatchToken = defineSecret("AUTOFIX_DISPATCH_TOKEN");

// Second line of the loop guard (the sink filter is the first): never process
// our own error logs, or a dispatcher bug would dispatch itself forever.
const SELF_NAMES = new Set(["autofixdispatcher", "autofixDispatcher"]);

exports.autofixDispatcher = onMessagePublished(
  // retry: false — a thrown handler would redeliver the message and
  // double-count occurrences; failures are recorded in the ledger instead.
  { topic: "autofix-errors", secrets: [dispatchToken], retry: false },
  async (event) => {
    const logEntry = event.data.message.json;
    if (!logEntry || typeof logEntry !== "object") return;

    const { functionName, message } = core.extractError(logEntry);
    if (SELF_NAMES.has(functionName)) return;

    const projectId = process.env.AUTOFIX_PROJECT_ID;
    const dispatchRepo = process.env.DISPATCH_REPO;
    if (!projectId || !dispatchRepo) {
      logger.error("dispatcher misconfigured: AUTOFIX_PROJECT_ID / DISPATCH_REPO missing");
      return;
    }
    const policy = {
      minOccurrences: Number(process.env.MIN_OCCURRENCES || 1),
      cooldownHours: Number(process.env.COOLDOWN_HOURS || 24),
      maxDispatchesPerDay: Number(process.env.MAX_DISPATCHES_PER_DAY || 10),
    };

    const normalized = core.normalizeMessage(message);
    const fp = core.fingerprint(projectId, normalized);
    const seenAt = logEntry.timestamp || new Date().toISOString();
    const nowIso = new Date().toISOString();

    const db = getFirestore();
    const ref = db.collection("autofix_incidents").doc(fp);
    const budgetRef = db.collection("autofix_meta").doc("dispatch_budget");

    const { action, doc } = await db.runTransaction(async (tx) => {
      const [snap, budgetSnap] = await Promise.all([tx.get(ref), tx.get(budgetRef)]);
      const prev = snap.exists
        ? snap.data()
        : {
            project: projectId,
            source: core.SOURCE,
            signal_type: core.SIGNAL_TYPE,
            function_name: functionName,
            normalized_message: normalized,
            sample_log_entry: JSON.stringify(core.truncateLogEntry(logEntry)),
            first_seen: seenAt,
            occurrence_count: 0,
            status: "open",
            dispatched_at: null,
            dispatch_count: 0,
          };
      const next = { ...prev, occurrence_count: prev.occurrence_count + 1, last_seen: seenAt };
      let action = core.decide(next, Date.now(), policy);
      if (action === "dispatch") {
        // Error-storm guardrail: a global daily cap across all fingerprints.
        // Over budget → the incident stays "open" and dispatches on its next
        // occurrence after the UTC day rolls over.
        const budget = core.spendDailyBudget(
          budgetSnap.exists ? budgetSnap.data() : null,
          nowIso.slice(0, 10),
          policy.maxDispatchesPerDay
        );
        if (budget.allowed) {
          next.status = "dispatched";
          next.dispatched_at = nowIso;
          next.dispatch_count = (next.dispatch_count || 0) + 1;
          tx.set(budgetRef, budget.doc);
        } else {
          action = "budget_exhausted";
        }
      }
      tx.set(ref, next);
      return { action, doc: next };
    });

    if (action === "budget_exhausted") {
      logger.warn("daily dispatch budget exhausted — incident counted, not dispatched", {
        fingerprint: fp,
        max_dispatches_per_day: policy.maxDispatchesPerDay,
      });
      return;
    }

    if (action !== "dispatch") return;

    const res = await fetch(`https://api.github.com/repos/${dispatchRepo}/dispatches`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${dispatchToken.value()}`,
        accept: "application/vnd.github+json",
        "x-github-api-version": "2022-11-28",
        "content-type": "application/json",
      },
      body: JSON.stringify({
        event_type: "autofix-incident",
        client_payload: {
          fingerprint: fp,
          project: projectId,
          occurrence_count: doc.occurrence_count,
          dispatch_count: doc.dispatch_count,
          first_seen: doc.first_seen,
          log_entry: core.truncateLogEntry(logEntry),
        },
      }),
    });

    if (res.status === 204) {
      logger.info("autofix incident dispatched", {
        fingerprint: fp,
        occurrence_count: doc.occurrence_count,
        dispatch_count: doc.dispatch_count,
      });
      return;
    }
    const body = (await res.text()).slice(0, 500);
    logger.error("repository_dispatch failed", { fingerprint: fp, status: res.status, body });
    // Next occurrence retries immediately (see core.decide). Not thrown:
    // Pub/Sub redelivery would double-count the occurrence.
    await ref.set({ status: "dispatch_failed" }, { merge: true });
  }
);
