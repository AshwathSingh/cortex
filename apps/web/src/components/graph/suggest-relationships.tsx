"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiError, apiRequest } from "@/lib/api";
import type { ConnectionDetectionPlan, ConnectionSummary } from "@/lib/api-types";

export function SuggestRelationships({ workspaceId, summary, onChanged }: {
  workspaceId: string; summary: ConnectionSummary; onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [plan, setPlan] = useState<ConnectionDetectionPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [sending, setSending] = useState(false);
  const [pendingRun, setPendingRun] = useState<{ id: string; baseline: ConnectionSummary } | null>(null);
  const [notice, setNotice] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const status = useRef<HTMLSpanElement>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const busy = sending || (pendingRun !== null && pendingRun.baseline === summary && pendingRun.id !== summary.run_id)
    || summary.detection_status === "queued" || summary.detection_status === "running";

  // Bridge the start response to the next status refresh, never an indefinite lock.
  // Server-side duplicate-run protection remains authoritative if polling fails.
  useEffect(() => {
    if (!pendingRun) return;
    const timer = window.setTimeout(() => setPendingRun(null), 15_000);
    return () => window.clearTimeout(timer);
  }, [pendingRun]);

  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    if (!dialog.current?.open) dialog.current?.showModal();
    cancel.current?.focus();
    apiRequest<ConnectionDetectionPlan>(`/api/workspaces/${workspaceId}/connections/plan`, { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setPlan(value); })
      .catch(() => { if (!controller.signal.aborted) setError("Unable to estimate detection. Please try again."); });
    return () => controller.abort();
  }, [open, attempt, workspaceId]);

  function close() {
    if (inFlight.current) return;
    dialog.current?.close();
    setOpen(false); trigger.current?.focus();
  }

  async function start() {
    if (!plan || error || inFlight.current || busy || !summary.enabled) return;
    inFlight.current = true; setSending(true); setError(null);
    try {
      const result = await apiRequest<{ status: "queued" | "no_changes"; run_id: string | null }>(
        `/api/workspaces/${workspaceId}/connections/detect`, { method: "POST", body: JSON.stringify({ revision: plan.revision }) });
      if (!mounted.current) return;
      setPendingRun(result.run_id ? { id: result.run_id, baseline: summary } : null);
      setNotice(result.status === "no_changes" ? "No new candidate relationships to check." : "Detection requested. Results will appear as they are found.");
      dialog.current?.close(); setOpen(false); status.current?.focus(); onChanged();
    } catch (failure) {
      if (mounted.current) { setError(failure instanceof ApiError ? failure.message : "Could not start detection. Please try again."); onChanged(); }
    } finally {
      inFlight.current = false;
      if (mounted.current) setSending(false);
    }
  }

  return <div className="flex flex-wrap items-center gap-2">
    <Button ref={trigger} size="small" disabled={!summary.enabled || busy} title={!summary.enabled ? "Relationship detection is not enabled on this server." : undefined}
      onClick={() => { setNotice(""); setPlan(null); setError(null); setOpen(true); }}>{busy ? "Detecting relationships…" : "Suggest relationships"}</Button>
    <span ref={status} role="status" tabIndex={-1} className="text-xs text-subtle outline-none">
      {busy ? "" : summary.detection_status === "limited" ? "Run limit reached. Request another run to continue."
        : summary.detection_status === "failed" ? "Detection stopped with errors. You can retry."
        : summary.detection_status === "complete" ? `${summary.last_run?.created ?? 0} added · ${summary.pending_review} awaiting review`
        : notice}
    </span>
    {open ? <dialog ref={dialog} aria-labelledby="detect-relationships-title" aria-describedby="detect-relationships-description"
      onCancel={(event) => { event.preventDefault(); close(); }}
      className="m-auto w-[min(30rem,calc(100%-2rem))] rounded-xl border border-border/50 bg-background p-6 text-foreground shadow-xl backdrop:bg-black/60">
      <h2 id="detect-relationships-title" className="text-base font-medium">Suggest relationships</h2>
      <p id="detect-relationships-description" className="mt-2 text-sm leading-6 text-muted">Detection runs only when you request it. It uses Jev to compare indexed items and may use paid API requests.</p>
      {plan ? <div className="mt-5 space-y-3 text-sm text-muted">
        <p>Up to <strong className="text-foreground">{plan.comparisons} comparisons</strong> this run{plan.candidate_pairs > plan.comparisons ? `, out of ${plan.candidate_pairs} candidate pairs` : ""}. Protected pairs may be skipped.</p>
        <p>Scores above {Math.round(plan.auto_add_above * 100)}% automatically add an inferred link. Scores from {Math.round(plan.review_floor * 100)}% through {Math.round(plan.auto_add_above * 100)}% go to review. Lower scores are discarded.</p>
        <p className="text-xs text-subtle">A confidence score is an estimate, not verification. Temporary failures may be retried, up to {plan.max_requests} API requests in total. Nothing starts when you cancel.</p>
        {plan.comparisons === 0 ? <p>No new candidate relationships to check. Sync a changed source before trying again.</p> : null}
      </div> : !error ? <p role="status" className="mt-5 text-sm text-muted">Estimating comparisons…</p> : null}
      {error ? <div role="alert" className="mt-4 text-sm text-danger">{error} <button type="button" disabled={sending} onClick={() => { setPlan(null); setError(null); setAttempt((value) => value + 1); }} className="underline">Refresh estimate</button></div> : null}
      <div className="mt-6 flex justify-end gap-2">
        <Button ref={cancel} variant="ghost" disabled={sending} onClick={close}>Cancel</Button>
        <Button variant="primary" disabled={!plan || !plan.comparisons || !!error || busy || !summary.enabled} onClick={() => void start()}>{sending ? "Starting…" : "Start detection"}</Button>
      </div>
    </dialog> : null}
  </div>;
}
