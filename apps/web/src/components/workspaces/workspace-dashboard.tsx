"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { ApiError, apiRequest } from "@/lib/api";
import type { WorkspaceDashboardMetrics } from "@/lib/api-types";
import { routes } from "@/lib/routes";

import { useWorkspace } from "./workspace-context";

const POLL_MS = 30_000;

type DashboardState =
  | { kind: "loading" }
  | { kind: "ready"; metrics: WorkspaceDashboardMetrics; error?: string }
  | { kind: "error"; message: string };

const metricCards = [
  {
    key: "total_nodes",
    label: "Graph nodes",
    description: "Artifacts mapped in this workspace",
    accent: "var(--cortex-graph-author)",
  },
  {
    key: "total_edges",
    label: "Connections",
    description: "Active relationships in the graph",
    accent: "var(--cortex-graph-pull-request)",
  },
  {
    key: "active_flags",
    label: "Active flags",
    description: "Items that may need review",
    accent: "var(--cortex-graph-issue)",
  },
  {
    key: "connected_sources",
    label: "Connected sources",
    description: "Repositories, documents, and integrations",
    accent: "var(--cortex-graph-channel)",
  },
] as const;

export function WorkspaceDashboard({ workspaceId }: { workspaceId: string }) {
  const { workspace } = useWorkspace();
  const [state, setState] = useState<DashboardState>({ kind: "loading" });
  const [refreshVersion, setRefreshVersion] = useState(0);
  const refresh = useCallback(() => {
    setRefreshVersion((current) => current + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    async function loadMetrics() {
      try {
        const metrics = await apiRequest<WorkspaceDashboardMetrics>(
          `/api/workspaces/${workspaceId}/dashboard`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) setState({ kind: "ready", metrics });
      } catch (error) {
        if (controller.signal.aborted) return;
        const message = error instanceof ApiError
          ? error.message
          : "Unable to load workspace statistics.";
        setState((current) => current.kind === "ready"
          ? { ...current, error: message }
          : { kind: "error", message });
      }
    }

    void loadMetrics();
    return () => controller.abort();
  }, [refreshVersion, workspaceId]);

  useEffect(() => {
    const timer = window.setInterval(refresh, POLL_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const headingName = workspace?.name?.trim() || "Workspace";

  return (
    <main className="mx-auto w-full max-w-7xl px-[var(--cortex-page-gutter)] py-8 sm:py-10">
      <header className="flex flex-wrap items-end justify-between gap-5">
        <div>
          <p className="text-sm text-subtle">Workspace overview</p>
          <h1 className="mt-1 text-3xl font-semibold tracking-tight text-foreground">{headingName}</h1>
          <p className="mt-2 text-sm text-muted">A current snapshot of your project knowledge.</p>
        </div>
        <button
          type="button"
          onClick={refresh}
          disabled={state.kind === "loading"}
          className="min-h-10 rounded-lg border border-border/50 px-3.5 text-sm font-medium text-muted transition-colors hover:bg-surface hover:text-foreground disabled:opacity-50"
        >
          Refresh stats
        </button>
      </header>

      {state.kind === "loading" ? (
        <section aria-label="Workspace statistics" role="status" className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {metricCards.map((card) => (
            <div key={card.key} className="h-36 animate-pulse rounded-2xl border border-border/30 bg-surface/35" />
          ))}
          <span className="sr-only">Loading workspace statistics</span>
        </section>
      ) : null}

      {state.kind === "error" ? (
        <section role="alert" className="mt-8 rounded-2xl border border-rose-400/25 bg-rose-400/5 p-5">
          <h2 className="font-medium text-foreground">Statistics unavailable</h2>
          <p className="mt-1 text-sm text-muted">{state.message}</p>
          <button type="button" onClick={refresh} className="mt-4 min-h-9 rounded-lg px-3 text-sm font-medium text-accent-bright hover:bg-accent/10">
            Try again
          </button>
        </section>
      ) : null}

      {state.kind === "ready" ? (
        <>
          {state.error ? (
            <p role="alert" className="mt-5 text-sm text-rose-300">
              Refresh failed. Showing the last successful statistics: {state.error}
            </p>
          ) : null}
          <section aria-label="Workspace statistics" className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {metricCards.map((card) => (
              <article key={card.key} className="relative min-h-36 overflow-hidden rounded-2xl border border-border/35 bg-surface/35 p-5 shadow-[0_12px_35px_rgb(0_0_0/0.12)]">
                <span aria-hidden="true" className="absolute inset-y-5 left-0 w-0.5 rounded-r-full" style={{ backgroundColor: card.accent }} />
                <h2 className="text-sm font-medium text-muted">{card.label}</h2>
                <p className="mt-3 text-4xl font-semibold tabular-nums tracking-tight text-foreground">
                  {state.metrics[card.key].toLocaleString()}
                </p>
                <p className="mt-2 text-xs text-subtle">{card.description}</p>
              </article>
            ))}
          </section>

          {state.metrics.flags_truncated ? (
            <p role="status" className="mt-4 text-sm text-muted">
              Flag count is based on the first 2,000 reviewable graph items.
            </p>
          ) : null}

          <section className="mt-8 flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-border/30 bg-surface/20 px-5 py-4">
            <div>
              <p className="text-sm font-medium text-foreground">Explore your workspace</p>
              <p className="mt-1 text-xs text-subtle">
                Updated {new Date(state.metrics.generated_at).toLocaleTimeString()} · refreshes every 30 seconds
              </p>
            </div>
            <nav aria-label="Workspace dashboard shortcuts" className="flex flex-wrap gap-2">
              <Link href={routes.workspace.graph(workspaceId)} className="rounded-lg border border-border/40 px-3 py-2 text-sm text-muted hover:bg-surface hover:text-foreground">Open graph</Link>
              <Link href={routes.workspace.review(workspaceId)} className="rounded-lg border border-border/40 px-3 py-2 text-sm text-muted hover:bg-surface hover:text-foreground">Review flags</Link>
              <Link href={routes.workspace.sources(workspaceId)} className="rounded-lg border border-border/40 px-3 py-2 text-sm text-muted hover:bg-surface hover:text-foreground">Manage sources</Link>
            </nav>
          </section>
        </>
      ) : null}
    </main>
  );
}
