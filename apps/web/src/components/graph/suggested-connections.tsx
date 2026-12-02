"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { FilterSelect } from "@/components/ui/filter-select";
import { routes } from "@/lib/routes";
import { ApiError, apiRequest } from "@/lib/api";
import type { ConnectionSuggestion, GraphNodeDetails } from "@/lib/api-types";

function label(value: string) { return value.replaceAll("_", " ").toLowerCase(); }
function kind(value: string) {
  return ({ PullRequest: "Pull request", DocumentSection: "Document section", Issue: "Issue", Document: "Document" } as Record<string, string>)[value] ?? value;
}

function ArtifactPreview({ workspaceId, artifact, position }: {
  workspaceId: string;
  artifact: ConnectionSuggestion["source"];
  position: "Source" | "Target";
}) {
  const [state, setState] = useState<{ content: string | null; failed: boolean } | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const separator = artifact.key.indexOf(":");
    const type = artifact.key.slice(0, separator);
    const id = artifact.key.slice(separator + 1);
    apiRequest<GraphNodeDetails>(`/api/workspaces/${workspaceId}/graph/nodes/${encodeURIComponent(type)}/${encodeURIComponent(id)}`, { signal: controller.signal })
      .then((details) => { if (!controller.signal.aborted) setState({ content: typeof details.content === "string" ? details.content : null, failed: false }); })
      .catch(() => { if (!controller.signal.aborted) setState({ content: null, failed: true }); });
    return () => controller.abort();
  }, [workspaceId, artifact.key, attempt]);

  const content = state?.content?.replace(/\s+/g, " ").trim() ?? "";
  return <section aria-label={`${position} artifact`} className="min-w-0 rounded-lg border border-border/30 bg-surface/15 p-4 sm:p-5">
    <p className="text-[11px] text-subtle">{position} · {kind(artifact.type)}</p>
    <p title={artifact.title} className="mt-2 line-clamp-3 break-words text-base font-medium leading-6 text-foreground [overflow-wrap:anywhere]">{artifact.title}</p>
    {state === null ? <p className="mt-4 text-sm text-subtle">Loading source text…</p>
      : state.failed ? <div className="mt-4 text-xs text-subtle"><p>Source text unavailable. Review the original before deciding.</p><button type="button" aria-label={`Retry source text for ${position.toLowerCase()}`} onClick={() => { setState(null); setAttempt((value) => value + 1); }} className="mt-1 min-h-9 text-muted underline hover:text-foreground">Retry source text</button></div>
      : content ? <>
        <p className="mt-4 break-words text-sm leading-6 text-muted">{content.slice(0, 240)}{content.length > 240 ? "…" : ""}</p>
        {content.length > 240 ? <details className="mt-3 text-xs text-muted" data-source-excerpt>
          <summary className="min-h-9 cursor-pointer py-2 text-subtle hover:text-foreground">Read more source text</summary>
          <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-6">{state.content?.slice(0, 3000)}{(state.content?.length ?? 0) > 3000 ? "…" : ""}</p>
        </details> : null}
      </> : <p className="mt-4 text-xs text-subtle">No source text indexed for this artifact.</p>}
    <a href={`${routes.workspace.graph(workspaceId)}?${new URLSearchParams({ node: artifact.key })}`} target="_blank" rel="noreferrer"
      className="mt-3 inline-flex min-h-9 items-center gap-1 text-xs text-muted hover:text-foreground">
      Open artifact <span aria-hidden="true">↗</span><span className="sr-only"> in a new tab</span>
    </a>
  </section>;
}

type Props = {
  workspaceId: string;
  canEdit: boolean;
  version: number;
  onChanged: () => void;
  onClose: () => void;
};

export function SuggestedConnections(props: Props) {
  return <SuggestionReview key={props.workspaceId} {...props} />;
}

function SuggestionReview({ workspaceId, canEdit, version, onChanged, onClose }: Props) {
  const [items, setItems] = useState<ConnectionSuggestion[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const error = actionError ?? loadError;
  const [busy, setBusy] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [showQueue, setShowQueue] = useState(false);
  const searchInput = useRef<HTMLInputElement>(null);
  const [type, setType] = useState("all");
  const [notice, setNotice] = useState("");
  const [retry, setRetry] = useState(0);
  const root = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const rowRefs = useRef(new Map<string, HTMLButtonElement>());
  const reviewed = useRef(new Set<string>());
  const actionController = useRef<AbortController | null>(null);

  useEffect(() => {
    const dialog = root.current;
    if (dialog && !dialog.open) dialog.showModal();
    heading.current?.focus();
    return () => { actionController.current?.abort(); if (dialog?.open) dialog.close(); };
  }, []);
  useEffect(() => { if (showQueue) searchInput.current?.focus(); }, [showQueue]);
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<ConnectionSuggestion[]>(`/api/workspaces/${workspaceId}/connections/suggestions`, { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) { setItems(next.filter((item) => !reviewed.current.has(item.id))); setLoadError(null); }
      })
      .catch(() => { if (!controller.signal.aborted) setLoadError("Unable to refresh suggestions. Visible items may be out of date."); });
    return () => controller.abort();
  }, [workspaceId, version, retry]);

  const query = search.trim().toLocaleLowerCase();
  const visible = (items ?? []).filter((item) => (type === "all" || item.relationship_type === type)
    && `${item.source.title} ${item.target.title} ${label(item.relationship_type)}`.toLocaleLowerCase().includes(query));
  const selected = visible.find((item) => item.id === selectedId) ?? visible[0];
  const index = selected ? visible.indexOf(selected) : -1;
  const types = Array.from(new Set([...(items ?? []).map((item) => item.relationship_type), ...(type !== "all" ? [type] : [])])).sort();

  function move(next: number) {
    const item = visible[Math.max(0, Math.min(visible.length - 1, next))];
    if (!item) return;
    setSelectedId(item.id);
    if (showQueue) {
      rowRefs.current.get(item.id)?.focus();
      rowRefs.current.get(item.id)?.scrollIntoView?.({ block: "nearest" });
    } else heading.current?.focus();
  }

  function closeReview() { root.current?.close(); onClose(); }

  function handleKeys(event: KeyboardEvent<HTMLElement>) {
    if (event.defaultPrevented) return;
    const target = event.target as HTMLElement;
    if (target.closest('input, textarea, [role="combobox"], [contenteditable="true"]')) return;
    if (event.key === "Escape") { event.preventDefault(); if (showQueue) setShowQueue(false); else closeReview(); return; }
    if (event.altKey || event.ctrlKey || event.metaKey || target.closest("[data-source-excerpt]")) return;
    if (event.key === "ArrowDown" || event.key === "j") { event.preventDefault(); move(index + 1); }
    if (event.key === "ArrowUp" || event.key === "k") { event.preventDefault(); move(index - 1); }
  }

  async function review(action: "approve" | "reject") {
    if (!selected || actionController.current || !canEdit) return;
    const item = selected;
    const actionTrigger = document.activeElement;
    const nextId = (visible[index + 1] ?? visible[index - 1])?.id ?? null;
    const controller = new AbortController();
    actionController.current = controller;
    setBusy(action);
    setActionError(null);
    setNotice("");
    try {
      await apiRequest(`/api/workspaces/${workspaceId}/connections/suggestions/${encodeURIComponent(item.id)}/${action}`, { method: "POST", signal: controller.signal });
      if (controller.signal.aborted) return;
      reviewed.current.add(item.id);
      setItems((current) => current?.filter((entry) => entry.id !== item.id) ?? current);
      setSelectedId((current) => !current || current === item.id ? nextId : current);
      setNotice(action === "approve" ? "Connection approved and added to the graph." : "Suggestion rejected. It will not be added to the graph.");
      onChanged();
      requestAnimationFrame(() => {
        if (root.current && (document.activeElement === actionTrigger || document.activeElement === document.body)) {
          if (nextId && showQueue) rowRefs.current.get(nextId)?.focus(); else heading.current?.focus();
        }
      });
    } catch (failure) {
      if (!controller.signal.aborted) setActionError(failure instanceof ApiError && failure.status === 403
        ? "You do not have permission to review suggestions."
        : `Could not ${action} this suggestion. Nothing was removed from this list; please try again.`);
    } finally {
      if (!controller.signal.aborted) { setBusy(null); actionController.current = null; }
    }
  }

  return <dialog id="suggested-connections-panel" ref={root} aria-label="Suggested connections" aria-modal="true"
    onCancel={(event) => { event.preventDefault(); closeReview(); }} onKeyDown={handleKeys}
    className="fixed inset-0 m-auto h-[min(46rem,calc(100dvh-2rem))] max-h-[calc(100dvh-2rem)] w-[min(60rem,calc(100vw-2rem))] max-w-none overflow-hidden rounded-xl border border-border/40 bg-background p-0 text-foreground shadow-2xl backdrop:bg-background/95 backdrop:backdrop-blur-sm open:flex open:flex-col">
    <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border/25 px-5 py-3 sm:px-7">
      <div>
        <h2 ref={heading} tabIndex={-1} className="text-sm font-medium text-foreground outline-none">Suggested connections</h2>
        <p className="mt-1 text-xs text-subtle">{items === null ? "Loading review…" : `${items.length} waiting for review`}</p>
      </div>
      <div className="flex items-center gap-2">
        <button type="button" aria-expanded={showQueue} aria-controls={showQueue ? "suggestion-queue" : undefined} onClick={() => setShowQueue((value) => !value)} className="min-h-11 rounded-md px-3 text-xs text-muted hover:bg-surface/50 hover:text-foreground sm:min-h-9">{showQueue ? "Back to review" : "Browse queue"}</button>
        <button type="button" onClick={closeReview} aria-label="Close suggested connections" className="min-h-11 min-w-11 rounded-md text-muted hover:bg-surface/50 hover:text-foreground sm:min-h-9 sm:min-w-9">×</button>
      </div>
    </header>
    {error ? <div role="alert" className="shrink-0 px-5 py-3 text-xs text-danger">{error} <button type="button" onClick={() => { setActionError(null); setRetry((value) => value + 1); }} className="underline">Refresh</button></div> : null}
    <p role="status" className={notice ? "shrink-0 px-5 py-2 text-xs text-muted" : "sr-only"}>{notice}</p>
    {showQueue ? <div className="flex min-h-0 flex-1 flex-col" id="suggestion-queue">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border/25 px-5 py-3 sm:px-7">
        <input ref={searchInput} type="search" aria-label="Search suggested connections" placeholder="Find an artifact…" value={search} onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); if (search) setSearch(""); else { setShowQueue(false); heading.current?.focus(); } } }}
          className="min-h-11 min-w-0 flex-1 rounded-md bg-surface/30 px-2.5 text-sm text-foreground placeholder:text-subtle focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9" />
        <FilterSelect label="Relationship type" value={type} onChange={setType} onClear={type !== "all" ? () => setType("all") : undefined}
          options={[{ value: "all", label: "All types" }, ...types.map((value) => ({ value, label: label(value) }))]} />
        {query || type !== "all" ? <button type="button" onClick={() => { setSearch(""); setType("all"); }} className="min-h-9 px-2 text-xs text-muted hover:text-foreground">Clear filters</button> : null}
      </div>
      <nav aria-label="Suggestions awaiting review" className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-2 sm:px-5">
        {visible.length ? <ol>{visible.map((item) => <li key={item.id}>
          <button ref={(element) => { if (element) rowRefs.current.set(item.id, element); else rowRefs.current.delete(item.id); }} type="button" aria-current={selected?.id === item.id ? "true" : undefined}
            onClick={() => { setSelectedId(item.id); setShowQueue(false); requestAnimationFrame(() => heading.current?.focus()); }}
            className={`w-full rounded-md px-3 py-3 text-left focus-visible:outline-2 focus-visible:outline-accent-bright ${selected?.id === item.id ? "bg-surface/70 text-foreground" : "text-muted hover:bg-surface/35"}`}>
            <span className="block truncate text-sm">{item.source.title}</span>
            <span className="mt-1 block truncate text-xs text-subtle">{label(item.relationship_type)} → {item.target.title}</span>
          </button>
        </li>)}</ol> : <p className="px-3 py-8 text-sm text-muted">{items === null ? "Loading suggestions…" : items.length === 0 ? "No connections are waiting for review." : "No suggestions match these filters."}</p>}
      </nav>
    </div> : selected ? <>
      <section className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-5 sm:px-7 sm:py-6" aria-label="Selected relationship">
        <div className="mb-5 flex items-center justify-between gap-2">
          <p className="text-xs text-subtle">{index + 1} of {visible.length}{query || type !== "all" ? " matching suggestions" : ""}</p>
          <div className="flex gap-1"><button type="button" aria-label="Previous suggestion" disabled={index === 0} onClick={() => move(index - 1)} className="min-h-9 rounded-md px-2 text-xs text-muted hover:bg-surface/50 disabled:opacity-30">← Previous</button><button type="button" aria-label="Next suggestion" disabled={index === visible.length - 1} onClick={() => move(index + 1)} className="min-h-9 rounded-md px-2 text-xs text-muted hover:bg-surface/50 disabled:opacity-30">Next →</button></div>
        </div>
        <p className="mb-5 text-center text-sm text-muted"><span className="font-medium text-foreground">Source</span> <span aria-hidden="true">→</span> {label(selected.relationship_type)} <span aria-hidden="true">→</span> <span className="font-medium text-foreground">Target</span></p>
        <div className="grid items-start gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:gap-5">
          <ArtifactPreview key={`${workspaceId}:${selected.source.key}`} workspaceId={workspaceId} artifact={selected.source} position="Source" />
          <ArtifactPreview key={`${workspaceId}:${selected.target.key}`} workspaceId={workspaceId} artifact={selected.target} position="Target" />
        </div>
        <details key={selected.id} className="mt-6 border-t border-border/25 pt-3 text-xs text-muted">
          <summary className="cursor-pointer py-2 text-subtle hover:text-foreground"><h3 className="inline text-xs font-medium">Agent rationale</h3><span className="ml-2">· {Math.round(selected.confidence * 100)}% agent score</span></summary>
          <p className="mt-2 whitespace-pre-wrap break-words leading-6">{selected.evidence || "No explanation was provided for this suggestion."}</p>
          <p className="mt-2 text-[11px] leading-5 text-subtle">An estimate, not verification. Check the source text before deciding.</p>
        </details>
      </section>
      <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-border/25 px-5 py-3 sm:px-7">
        <span className="text-[11px] text-subtle">J / K to navigate · Esc to return to graph</span>
        {canEdit ? <div className="ml-auto flex items-center gap-2">
          <button type="button" disabled={busy !== null} onClick={() => void review("reject")} className="min-h-11 rounded-md px-4 text-sm text-muted hover:bg-surface/60 hover:text-foreground disabled:opacity-40 sm:min-h-9">{busy === "reject" ? "Rejecting…" : "Reject"}</button>
          <button type="button" disabled={busy !== null} onClick={() => void review("approve")} className="min-h-11 rounded-md bg-accent px-5 text-sm font-medium text-white hover:bg-accent-bright disabled:opacity-40 sm:min-h-9">{busy === "approve" ? "Approving…" : "Approve"}</button>
        </div> : <p className="text-xs text-subtle">You can inspect suggestions. You do not have permission to approve or reject them.</p>}
      </footer>
    </> : <div className="flex min-h-0 flex-1 items-center justify-center px-5 py-8 text-sm text-muted">{items === null ? error ? "Suggestions could not be loaded." : "Loading suggestions…" : items.length === 0 ? "No connections are waiting for review." : "No suggestions match these filters."}</div>}
  </dialog>;
}
