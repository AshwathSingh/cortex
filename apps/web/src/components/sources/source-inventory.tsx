"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { SourceChooser } from "@/components/sources/source-chooser";
import { IndexedChannels } from "@/components/sources/indexed-channels";
import {
  RemoveSourceModal,
  type RemovalTarget,
} from "@/components/sources/remove-source-modal";
import { ChatConnections } from "@/components/sources/chat-connections";
import { SourceFailureList } from "@/components/sources/source-failures";
import { SourceStatus } from "@/components/sources/source-status";
import { DocumentUpload } from "@/components/uploads/document-upload";
import { Button, buttonClassName } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { FeedbackAlert } from "@/components/ui/feedback-alert";
import { PageHeader, PageShell } from "@/components/ui/page-layout";
import { useWorkspace } from "@/components/workspaces/workspace-context";
import { ApiError, apiRequest } from "@/lib/api";
import type { IngestResult, SourceKind, SourceSyncStatus, WorkspaceSource } from "@/lib/api-types";
import { routes } from "@/lib/routes";
import { githubUrl, isChatKind, sourceKindMeta } from "@/lib/source-kinds";
import { useSourceFailures } from "@/lib/use-source-failures";
import {
  notifySourceRemoval,
  subscribeSourceRemovals,
} from "@/lib/workspace-data-events";
import { canManageSources } from "@/lib/workspace-permissions";

type State =
  | { kind: "loading" }
  | { kind: "ready"; sources: WorkspaceSource[] }
  | { kind: "error"; message: string };

/**
 * How often the list refreshes while an ingestion is running.
 *
 * Ingestion is synchronous server-side (US-7 has no job queue), so a large repo
 * holds the POST open for minutes and the request can easily outlive the page.
 * Polling is what gets the row to SUCCESS or FAILED either way -- the server
 * keeps going, and `data_sources` is where it reports.
 */
const SYNC_POLL_MS = 5_000;

function RepositoryIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-5"
    >
      <path d="M5 4.5A2.5 2.5 0 0 1 7.5 2H19v17H7.5A2.5 2.5 0 0 0 5 21.5v-17Z" />
      <path d="M5 18.5A2.5 2.5 0 0 1 7.5 16H19M9 6h6" />
    </svg>
  );
}

function ArrowUpRightIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-4"
    >
      <path d="M6 14 14 6M7 6h7v7" />
    </svg>
  );
}

function DocumentIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-5"
    >
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" />
      <path d="M14 3v5h5M9 13h6M9 17h4" />
    </svg>
  );
}

function ChatIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-5"
    >
      <path d="M20 14.5A2.5 2.5 0 0 1 17.5 17H9l-4 3v-3.5A2.5 2.5 0 0 1 4 14V6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v8Z" />
    </svg>
  );
}

function sourceIcon(kind: string) {
  if (kind === "upload") return <DocumentIcon />;
  if (kind === "github") return <RepositoryIcon />;
  return <ChatIcon />;
}

function itemLabel(count: number, singular: string) {
  return `${count.toLocaleString()} ${count === 1 ? singular : `${singular}s`}`;
}

export function SourceInventory({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const { workspace, isLoading: isWorkspaceLoading } = useWorkspace();
  const [state, setState] = useState<State>({ kind: "loading" });
  const [requestVersion, setRequestVersion] = useState(0);
  const [syncingRepo, setSyncingRepo] = useState<string | null>(null);
  const [removalTarget, setRemovalTarget] = useState<RemovalTarget | null>(
    null,
  );
  const [removalNotice, setRemovalNotice] = useState<string | null>(null);
  const [expandedSource, setExpandedSource] = useState<string | null>(null);
  const removalTrigger = useRef<HTMLButtonElement | null>(null);
  const noticeRef = useRef<HTMLParagraphElement | null>(null);
  const inventoryHeading = useRef<HTMLHeadingElement | null>(null);
  const [search, setSearch] = useState("");
  const [provider, setProvider] = useState<SourceKind | "all">("all");
  const [status, setStatus] = useState<SourceSyncStatus | "all">("all");
  const [syncError, setSyncError] = useState<string | null>(null);
  const resyncControllerRef = useRef<AbortController | null>(null);
  // T-12.2: the same list the workspace banner counts, so the two cannot
  // disagree about what is broken.
  const { failures, refresh: refreshFailures } = useSourceFailures(workspaceId);

  useEffect(
    () =>
      subscribeSourceRemovals(workspaceId, () =>
        setRequestVersion((version) => version + 1),
      ),
    [workspaceId],
  );

  useEffect(() => () => resyncControllerRef.current?.abort(), []);

  useEffect(() => {
    const controller = new AbortController();

    async function loadSources() {
      try {
        const sources = await apiRequest<WorkspaceSource[]>(
          `/api/workspaces/${workspaceId}/sources`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) setState({ kind: "ready", sources });
      } catch (requestError) {
        if (controller.signal.aborted) return;
        if (requestError instanceof ApiError && requestError.status === 401) {
          router.replace("/login");
          return;
        }
        setState({
          kind: "error",
          message:
            requestError instanceof ApiError
              ? requestError.message
              : "Unable to load workspace sources.",
        });
      }
    }

    void loadSources();
    return () => controller.abort();
  }, [requestVersion, router, workspaceId]);

  const sources = state.kind === "ready" ? state.sources : [];
  const canAddSources = canManageSources(workspace?.permissions);
  const statusRank = { FAILED: 0, PENDING: 1, SUCCESS: 2 };
  const effectiveStatus = (source: WorkspaceSource) =>
    syncingRepo === source.repo ? "PENDING" : source.status;
  const query = search.trim().toLocaleLowerCase();
  const visibleSources = sources
    .filter((source) => {
      const meta = sourceKindMeta(source.kind);
      return (provider === "all" || source.kind === provider)
        && (status === "all" || effectiveStatus(source) === status)
        && `${meta.title(source)} ${meta.noun}`.toLocaleLowerCase().includes(query);
    })
    .sort((left, right) =>
      statusRank[effectiveStatus(left)] - statusRank[effectiveStatus(right)]
      || sourceKindMeta(left.kind).title(left).localeCompare(sourceKindMeta(right.kind).title(right)),
    );
  const hasFilters = Boolean(query) || provider !== "all" || status !== "all";

  function clearFilters() {
    setSearch("");
    setProvider("all");
    setStatus("all");
  }

  const indexedItems = sources.reduce(
    (total, source) => total + source.total_items,
    0,
  );
  // The row the user just clicked counts as syncing before the server reports
  // it, so polling starts immediately rather than after the first poll.
  const isSyncing =
    syncingRepo !== null ||
    sources.some((source) => source.status === "PENDING");

  useEffect(() => {
    if (!isSyncing) return;
    // Bumping the version re-runs the loader without flipping back to the
    // loading state, so a poll never blanks the list.
    const timer = setInterval(
      () => setRequestVersion((version) => version + 1),
      SYNC_POLL_MS,
    );
    return () => clearInterval(timer);
  }, [isSyncing]);

  useEffect(() => {
    if (state.kind === "loading" || isWorkspaceLoading || !canAddSources)
      return;
    function focusSourceControl() {
      const target = document.getElementById(window.location.hash.slice(1));
      if (!target || !["documents", "slack", "discord"].includes(target.id))
        return;
      target.scrollIntoView({ block: "start" });
      target.focus({ preventScroll: true });
    }
    focusSourceControl();
    window.addEventListener("hashchange", focusSourceControl);
    return () => window.removeEventListener("hashchange", focusSourceControl);
  }, [state.kind, isWorkspaceLoading, canAddSources, workspaceId]);

  /**
   * Re-ingest a repository that is already connected. The repo is known, so
   * this needs no form -- it is the same `POST /api/ingest/github` the ingest
   * page sends, which upserts the source to PENDING before it starts fetching.
   *
   * One ingestion at a time: it is heavy and shares the workspace's GitHub rate
   * limit, so every button is disabled while any source in the workspace is
   * PENDING -- including one somebody else started, which the poll reports.
   */
  async function resync(repo: string) {
    const controller = new AbortController();
    resyncControllerRef.current = controller;
    setSyncError(null);
    setSyncingRepo(repo);

    try {
      await apiRequest<IngestResult>("/api/ingest/github", {
        method: "POST",
        body: JSON.stringify({
          repo_url: githubUrl(repo),
          workspace_id: workspaceId,
        }),
        signal: controller.signal,
      });
    } catch (requestError) {
      if (controller.signal.aborted) return;
      if (requestError instanceof ApiError && requestError.status === 401) {
        router.replace("/login");
        return;
      }
      // The server records its own failures against the source, so the row will
      // carry the reason. This covers what never reached it.
      setSyncError(
        requestError instanceof ApiError
          ? requestError.message
          : `Could not re-sync ${repo}. The Cortex server is unreachable.`,
      );
    } finally {
      if (!controller.signal.aborted) {
        setSyncingRepo(null);
        setRequestVersion((version) => version + 1);
        refreshFailures();
      }
      if (resyncControllerRef.current === controller) {
        resyncControllerRef.current = null;
      }
    }
  }

  return (
    <PageShell>
      <PageHeader
        headingId="sources-title"
        title="Sources"
        description="Repositories, documents, and conversations connected to this workspace."
        action={
          canAddSources ? (
            <Link
              href={routes.workspace.addSource(workspaceId)}
              className={buttonClassName({ variant: "primary", size: "small" })}
            >
              Add source
            </Link>
          ) : undefined
        }
      />

      {removalNotice ? (
        <p
          ref={noticeRef}
          tabIndex={-1}
          role="status"
          className="mt-6 rounded-xl border border-border/30 bg-surface-raised px-4 py-3 text-sm text-foreground"
        >
          {removalNotice}
        </p>
      ) : null}

      {state.kind === "loading" || isWorkspaceLoading ? (
        <p role="status" className="mt-12 text-sm text-muted">
          Loading sources…
        </p>
      ) : null}

      {state.kind === "error" ? (
        <div className="mt-10 max-w-2xl">
          <FeedbackAlert message={state.message} />
          <button
            type="button"
            onClick={() => {
              setState({ kind: "loading" });
              setRequestVersion((version) => version + 1);
            }}
            className="mt-4 text-sm font-semibold text-accent-bright transition-colors hover:text-foreground"
          >
            Try again
          </button>
        </div>
      ) : null}

      {state.kind === "ready" && !isWorkspaceLoading ? (
        <SourceFailureList
          workspaceId={workspaceId}
          failures={failures}
          onChanged={() => {
            setRequestVersion((version) => version + 1);
            refreshFailures();
          }}
        />
      ) : null}

      {state.kind === "ready" && !isWorkspaceLoading && sources.length === 0 ? (
        <EmptyState
          icon={<RepositoryIcon />}
          title={
            canAddSources
              ? "Connect your first source"
              : "No indexed sources yet"
          }
          description={
            canAddSources
              ? "Choose a repository, document, Slack channel or Discord channel to start building this workspace’s memory."
              : "Repositories, documents and chat channels appear here once a member with source management access adds them."
          }
          action={<SourceChooser workspaceId={workspaceId} />}
        />
      ) : null}

      {state.kind === "ready" && !isWorkspaceLoading && sources.length > 0 ? (
        <section aria-labelledby="indexed-sources-heading" className="mt-8">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h2
                ref={inventoryHeading}
                tabIndex={-1}
                id="indexed-sources-heading"
                className="text-xs font-medium text-muted"
              >
                Indexed sources
              </h2>
              <p className="text-xs text-subtle">
                {itemLabel(sources.length, "source")} ·{" "}
                {itemLabel(indexedItems, "item")} indexed
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-y border-border/25 py-1.5">
            <label className="relative w-full min-w-0 sm:w-60 lg:w-72">
              <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" className="pointer-events-none absolute left-2 top-1/2 size-4 -translate-y-1/2 text-subtle">
                <circle cx="8.5" cy="8.5" r="5" />
                <path d="m12.5 12.5 4 4" />
              </svg>
              <span className="sr-only">Search sources</span>
              <input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search sources…"
                className="min-h-11 w-full rounded-md bg-transparent pl-8 pr-2 text-xs text-foreground placeholder:text-subtle hover:bg-surface/35 focus:bg-surface/35 focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9"
              />
            </label>
            <label className="relative">
              <span className="sr-only">Source provider</span>
              <select
                value={provider}
                onChange={(event) => setProvider(event.target.value as SourceKind | "all")}
                className="min-h-11 cursor-pointer appearance-none rounded-md border-0 bg-transparent py-1 pl-2 pr-7 text-xs text-muted hover:bg-surface/50 focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 [&>option]:bg-background"
              >
                <option value="all">All providers</option>
                <option value="github">GitHub</option>
                <option value="upload">Documents</option>
                <option value="slack">Slack</option>
                <option value="discord">Discord</option>
              </select>
              <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" className="pointer-events-none absolute right-2 top-1/2 size-3 -translate-y-1/2 text-subtle">
                <path d="m4 6 4 4 4-4" />
              </svg>
            </label>
            <label className="relative">
              <span className="sr-only">Source status</span>
              <select
                value={status}
                onChange={(event) => setStatus(event.target.value as SourceSyncStatus | "all")}
                className="min-h-11 cursor-pointer appearance-none rounded-md border-0 bg-transparent py-1 pl-2 pr-7 text-xs text-muted hover:bg-surface/50 focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 [&>option]:bg-background"
              >
                <option value="all">All statuses</option>
                <option value="FAILED">Needs attention</option>
                <option value="PENDING">Syncing</option>
                <option value="SUCCESS">Connected</option>
              </select>
              <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" className="pointer-events-none absolute right-2 top-1/2 size-3 -translate-y-1/2 text-subtle">
                <path d="m4 6 4 4 4-4" />
              </svg>
            </label>
          </div>
          {hasFilters ? (
            <div className="flex items-center justify-between gap-3 pt-2 text-xs text-muted">
              <p role="status">Showing {visibleSources.length} of {itemLabel(sources.length, "source")}</p>
              <button type="button" onClick={clearFilters} className="min-h-11 px-2 text-accent-bright hover:text-foreground">
                Clear filters
              </button>
            </div>
          ) : null}
          <FeedbackAlert message={syncError} />
          {visibleSources.length === 0 ? (
            <p className="py-8 text-sm text-muted">No sources match these filters.</p>
          ) : null}
          <ul aria-label="Indexed sources" className="divide-y divide-border/20">
            {visibleSources.map((source) => {
              const isResyncing = syncingRepo === source.repo;
              const meta = sourceKindMeta(source.kind);
              const title = meta.title(source);
              const href = meta.href(source);
              return (
                <li
                  key={`${source.kind}:${source.repo}`}
                  className="grid gap-3 py-4 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <span className="grid size-8 shrink-0 place-items-center text-subtle">
                      {sourceIcon(source.kind)}
                    </span>
                    <div className="min-w-0">
                      {href ? (
                        <a
                          href={href}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex max-w-full items-center gap-1.5 text-sm font-medium text-foreground transition-colors hover:text-accent-bright"
                        >
                          <span className="truncate">{title}</span>
                          <ArrowUpRightIcon />
                          {meta.destination ? (
                            <span className="sr-only">
                              {` (opens on ${meta.destination})`}
                            </span>
                          ) : null}
                        </a>
                      ) : (
                        // An uploaded file was read and discarded, and Slack
                        // has no addressable URL for a team that does not depend
                        // on its own subdomain, so there is nothing to open.
                        <p className="truncate text-sm font-medium text-foreground">
                          {title}
                        </p>
                      )}
                      <SourceStatus
                        source={
                          isResyncing
                            ? { ...source, status: "PENDING" }
                            : source
                        }
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 lg:justify-end">
                    <dl className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
                      {meta.countColumns.map((column) => (
                        <div key={column.label} className="flex items-baseline gap-1.5">
                          <dt className="text-xs text-subtle">
                            {column.label}
                          </dt>
                          <dd className="order-first font-mono text-xs tabular-nums text-muted">
                            {column.value(source).toLocaleString()}
                          </dd>
                        </div>
                      ))}
                    </dl>
                    {canAddSources && source.kind === "github" ? (
                      <Button
                        type="button"
                        size="small"
                        variant="ghost"
                        aria-label={`Re-sync ${title}`}
                        onClick={() => void resync(source.repo)}
                        disabled={isSyncing || source.status === "PENDING"}
                      >
                        Re-sync
                      </Button>
                    ) : null}
                    {canAddSources && isChatKind(source.kind) ? (
                      <Button
                        type="button"
                        size="small"
                        variant="muted"
                        aria-expanded={
                          expandedSource === `${source.kind}:${source.repo}`
                        }
                        onClick={() =>
                          setExpandedSource(
                            expandedSource === `${source.kind}:${source.repo}`
                              ? null
                              : `${source.kind}:${source.repo}`,
                          )
                        }
                      >
                        Manage channels
                      </Button>
                    ) : null}
                    {canAddSources &&
                    ["github", "upload", "slack", "discord"].includes(
                      source.kind,
                    ) ? (
                      <Button
                        type="button"
                        size="small"
                        variant="ghost"
                        aria-label={`Remove ${title}`}
                        onClick={(event) => {
                          removalTrigger.current = event.currentTarget;
                          setRemovalTarget({ source });
                        }}
                      >
                        Remove
                      </Button>
                    ) : null}
                  </div>
                  {canAddSources &&
                  isChatKind(source.kind) &&
                  expandedSource === `${source.kind}:${source.repo}` ? (
                    <IndexedChannels
                      key={`${source.kind}:${source.repo}:${requestVersion}`}
                      workspaceId={workspaceId}
                      source={source}
                      onRemove={(target, trigger) => {
                        removalTrigger.current = trigger;
                        setRemovalTarget(target);
                      }}
                    />
                  ) : null}
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {/* Both shown even with nothing indexed yet: uploading a PRD or
          connecting Slack is how an empty workspace gets its first source, and
          neither is a repository. */}
      {state.kind !== "loading" && !isWorkspaceLoading && canAddSources ? (
        <DocumentUpload
          workspaceId={workspaceId}
          onUploaded={() => setRequestVersion((version) => version + 1)}
        />
      ) : null}
      {state.kind !== "loading" && !isWorkspaceLoading && canAddSources ? (
        <ChatConnections
          workspaceId={workspaceId}
          onIngested={() => setRequestVersion((version) => version + 1)}
        />
      ) : null}
      {removalTarget ? (
        <RemoveSourceModal
          key={`${workspaceId}:${removalTarget.source.kind}:${removalTarget.source.repo}:${removalTarget.channel?.id ?? ""}`}
          workspaceId={workspaceId}
          target={removalTarget}
          onClose={() => {
            setRemovalTarget(null);
            requestAnimationFrame(() => {
              if (removalTrigger.current?.isConnected)
                removalTrigger.current.focus();
              else (inventoryHeading.current ?? noticeRef.current)?.focus();
            });
          }}
          onRemoved={(title) => {
            const removed = removalTarget;
            if (syncingRepo === removed.source.repo) {
              resyncControllerRef.current?.abort();
              setSyncingRepo(null);
            }
            setRemovalTarget(null);
            setRemovalNotice(`${title} was removed from this workspace.`);
            if (!removed.channel)
              setState((current) =>
                current.kind === "ready"
                  ? {
                      kind: "ready",
                      sources: current.sources.filter(
                        (source) =>
                          source.kind !== removed.source.kind ||
                          source.repo !== removed.source.repo,
                      ),
                    }
                  : current,
              );
            notifySourceRemoval(workspaceId);
            router.refresh();
            requestAnimationFrame(() => {
              if (removed.channel && removalTrigger.current?.isConnected)
                removalTrigger.current.focus();
              else (inventoryHeading.current ?? noticeRef.current)?.focus();
            });
          }}
        />
      ) : null}
    </PageShell>
  );
}
