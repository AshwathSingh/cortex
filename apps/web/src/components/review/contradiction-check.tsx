"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { FeedbackAlert } from "@/components/ui/feedback-alert";
import { ApiError, apiRequest } from "@/lib/api";
import type { ContradictionCheckPlan, ContradictionCheckStatus } from "@/lib/api-types";

/**
 * US-30: asking Jev to find contradictions by meaning.
 *
 * Paid analysis never runs behind the reader's back, the same contract as the
 * Connection Agent: an editor sees what a run would send, agrees to it, and the
 * check runs in the background. The estimate carries a revision, so a check
 * started from a stale estimate is refused rather than spending more than was
 * agreed.
 */

const POLL_MS = 3_000;
const ACTIVE = new Set(["queued", "running"]);

function percent(value: number) {
  return `${Math.round(value * 100)}%`;
}

export function ContradictionCheck({
  workspaceId,
  canRun,
  onFinished,
}: {
  workspaceId: string;
  canRun: boolean;
  onFinished: () => void;
}) {
  const base = `/api/workspaces/${workspaceId}/flags/contradictions` as const;
  const [status, setStatus] = useState<ContradictionCheckStatus | null>(null);
  const [plan, setPlan] = useState<ContradictionCheckPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const wasActive = useRef(false);
  //: Bumped to read the status again: after starting a check, and while polling.
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const next = await apiRequest<ContradictionCheckStatus>(`${base}/status`);
        if (cancelled) return;
        setStatus(next);
        if (wasActive.current && !ACTIVE.has(next.status)) {
          const run = next.last_run;
          setMessage(
            next.status === "failed"
              ? "The contradiction check could not finish. Try again later."
              : run
                ? `Checked ${run.checked} ${run.checked === 1 ? "pair" : "pairs"} and found ${run.contradictions} ${run.contradictions === 1 ? "contradiction" : "contradictions"}.${next.status === "limited" ? " More pairs are left; run the check again to continue." : ""}`
                : "The contradiction check finished.",
          );
          onFinished();
        }
        wasActive.current = ACTIVE.has(next.status);
      } catch {
        // Status is a convenience; the queue itself still works without it.
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [base, onFinished, version]);

  useEffect(() => {
    if (!status || !ACTIVE.has(status.status)) return;
    const timer = window.setInterval(() => setVersion((current) => current + 1), POLL_MS);
    return () => window.clearInterval(timer);
  }, [status]);

  async function estimate() {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setPlan(await apiRequest<ContradictionCheckPlan>(`${base}/plan`));
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Unable to estimate the check.");
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    if (!plan) return;
    setBusy(true);
    setError(null);
    try {
      const result = await apiRequest<{ status: string }>(`${base}/check`, {
        method: "POST",
        body: JSON.stringify({ revision: plan.revision }),
      });
      setPlan(null);
      if (result.status === "no_changes") {
        setMessage("Every related pair has already been checked.");
      } else {
        wasActive.current = true;
        setVersion((current) => current + 1);
      }
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Unable to start the check.");
      if (requestError instanceof ApiError && requestError.status === 409) setPlan(null);
    } finally {
      setBusy(false);
    }
  }

  if (!status) return null;
  if (!status.enabled) {
    return (
      <p className="mt-6 text-xs text-subtle">
        Contradictions found by meaning need Jev, which is not configured on this server. Title-matching contradictions are still checked.
      </p>
    );
  }

  const running = ACTIVE.has(status.status);
  return (
    <section aria-label="Contradiction check" className="mt-6 rounded-lg border border-border/25 px-4 py-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-muted">
          {running
            ? "Jev is checking related items for contradictions…"
            : "Jev can compare related items and flag ones that contradict each other in meaning, not just in wording."}
        </p>
        {canRun && !plan && !running ? (
          <Button type="button" size="small" variant="ghost" onClick={() => void estimate()} disabled={busy}>
            {busy ? "Estimating…" : "Check for contradictions"}
          </Button>
        ) : null}
      </div>
      {plan ? (
        <div className="mt-3 border-t border-border/20 pt-3">
          {plan.comparisons === 0 ? (
            <p className="text-muted">Every related pair has already been checked, so there is nothing to send.</p>
          ) : (
            <p className="text-muted">
              Jev will compare {plan.comparisons} {plan.comparisons === 1 ? "pair" : "pairs"} of related items (at most {plan.max_requests} requests).
              {plan.already_checked ? ` ${plan.already_checked} unchanged ${plan.already_checked === 1 ? "pair is" : "pairs are"} skipped.` : ""}
              {" "}A pair is flagged when Jev is at least {percent(plan.threshold)} sure they cannot both hold.
            </p>
          )}
          <div className="mt-3 flex gap-2">
            {plan.comparisons > 0 ? (
              <Button type="button" size="small" onClick={() => void start()} disabled={busy}>
                {busy ? "Starting…" : "Run check"}
              </Button>
            ) : null}
            <Button type="button" size="small" variant="ghost" onClick={() => setPlan(null)} disabled={busy}>
              {plan.comparisons > 0 ? "Cancel" : "Close"}
            </Button>
          </div>
        </div>
      ) : null}
      {message ? <p role="status" className="mt-3 text-muted">{message}</p> : null}
      <FeedbackAlert message={error} />
    </section>
  );
}
