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

  return <section aria-label={`${position} artifact`} className="min-w-0">
    <p className="text-[11px] text-subtle">{position} · {kind(artifact.type)}</p>
    <p className="mt-1 break-words text-sm font-medium leading-5 text-foreground [overflow-wrap:anywhere]">{artifact.title}</p>
    {state === null ? <p className="mt-2 text-xs text-subtle">Loading source text…</p>
      : state.failed ? <div className="mt-2 text-xs text-subtle"><p>Source text unavailable. Review the original before deciding.</p><button type="button" aria-label={`Retry source text for ${position.toLowerCase()}`} onClick={() => { setState(null); setAttempt((value) => value + 1); }} className="mt-1 min-h-9 text-muted underline hover:text-foreground">Retry source text<span className="sr-only"> for {position.toLowerCase()}</span></button></div>
      : state.content?.trim() ? <details className="mt-2 text-xs text-muted" open>
        <summary className="cursor-pointer text-subtle hover:text-foreground">Source excerpt</summary>
        <p className="mt-1 max-h-28 overflow-y-auto whitespace-pre-wrap break-words border-l border-border/35 pl-3 leading-5">{state.content.slice(0, 1400)}{state.content.length > 1400 ? "…" : ""}</p>
      </details> : <p className="mt-2 text-xs text-subtle">No source text indexed for this artifact.</p>}
    <a href={`${routes.workspace.graph(workspaceId)}?${new URLSearchParams({ node: artifact.key })}`} target="_blank" rel="noreferrer"
      className="mt-2 inline-flex min-h-9 items-center gap-1 text-xs text-accent-bright hover:text-foreground">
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
  const [type, setType] = useState("all");
  const [notice, setNotice] = useState("");
  const [retry, setRetry] = useState(0);
  const root = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const rowRefs = useRef(new Map<string, HTMLButtonElement>());
  const reviewed = useRef(new Set<string>());
  const actionController = useRef<AbortController | null>(null);

  useEffect(() => { heading.current?.focus(); return () => actionController.current?.abort(); }, []);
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
    rowRefs.current.get(item.id)?.focus();
    rowRefs.current.get(item.id)?.scrollIntoView?.({ block: "nearest" });
  }

  function handleKeys(event: KeyboardEvent<HTMLElement>) {
    if (event.defaultPrevented) return;
    const target = event.target as HTMLElement;
    if (target.closest('input, textarea, [role="combobox"], [contenteditable="true"]')) return;
    if (event.key === "Escape") { event.preventDefault(); onClose(); return; }
    if (event.altKey || event.ctrlKey || event.metaKey) return;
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
          if (nextId) rowRefs.current.get(nextId)?.focus(); else heading.current?.focus();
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

  return <aside id="suggested-connections-panel" ref={root} aria-label="Suggested connections" onKeyDown={handleKeys} className="flex h-full min-h-0 flex-col overflow-y-auto bg-background">
    <header className="flex shrink-0 items-start justify-between gap-3 border-b border-border/25 px-4 py-3">
      <div>
        <h2 ref={heading} tabIndex={-1} className="text-sm font-medium text-foreground">Suggested connections <span className="ml-1 text-xs tabular-nums text-subtle">{items?.length ?? ""}</span></h2>
        <p className="mt-1 text-xs text-subtle">Review before adding to the graph.</p>
      </div>
      <button type="button" onClick={onClose} aria-label="Close suggested connections" className="min-h-11 min-w-11 rounded-md text-muted hover:bg-surface/50 hover:text-foreground sm:min-h-9 sm:min-w-9">×</button>
    </header>
    <div className="shrink-0 border-b border-border/25 px-4 py-2">
      <div className="flex items-center gap-2">
        <input type="search" aria-label="Search suggested connections" placeholder="Find an artifact…" value={search} onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); if (search) setSearch(""); else onClose(); } }}
          className="min-h-11 min-w-0 flex-1 rounded-md bg-surface/30 px-2.5 text-xs text-foreground placeholder:text-subtle focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9" />
        <FilterSelect label="Relationship type" value={type} onChange={setType} onClear={type !== "all" ? () => setType("all") : undefined}
          options={[{ value: "all", label: "All types" }, ...types.map((value) => ({ value, label: label(value) }))]} />
      </div>
      {query || type !== "all" ? <div className="mt-1 flex items-center justify-between text-xs text-subtle"><span>{visible.length} matching</span><button type="button" onClick={() => { setSearch(""); setType("all"); }} className="min-h-9 px-2 text-muted hover:text-foreground">Clear filters</button></div> : null}
    </div>
    {error ? <div role="alert" className="shrink-0 px-4 py-2 text-xs text-danger">{error} <button type="button" onClick={() => { setActionError(null); setRetry((value) => value + 1); }} className="underline">Refresh</button></div> : null}
    <p role="status" className={notice ? "shrink-0 px-4 py-2 text-xs text-muted" : "sr-only"}>{notice}</p>
    {items === null ? <p className="px-4 py-5 text-sm text-muted">{error ? "Suggestions could not be loaded." : "Loading suggestions…"}</p>
      : items.length === 0 ? <div className="px-4 py-8 text-sm text-muted">No connections are waiting for review.</div>
      : visible.length === 0 ? <p className="px-4 py-8 text-sm text-muted">No suggestions match these filters.</p>
      : <>
        <nav aria-label="Suggestions awaiting review" className="max-h-[30%] min-h-24 shrink-0 overflow-y-auto overscroll-contain border-b border-border/25 p-1.5">
          <ol>{visible.map((item) => <li key={item.id}>
            <button ref={(element) => { if (element) rowRefs.current.set(item.id, element); else rowRefs.current.delete(item.id); }} type="button" aria-current={selected?.id === item.id ? "true" : undefined}
              onClick={() => setSelectedId(item.id)} className={`w-full rounded-md px-2.5 py-2 text-left focus-visible:outline-2 focus-visible:outline-accent-bright ${selected?.id === item.id ? "bg-surface/70 text-foreground" : "text-muted hover:bg-surface/35"}`}>
              <span className="flex items-center justify-between gap-3 text-[11px] text-subtle"><span>{label(item.relationship_type)}</span><span className="shrink-0 tabular-nums">{Math.round(item.confidence * 100)}% agent score</span></span>
              <span className="mt-1 block truncate text-xs">{item.source.title}</span>
              <span className="mt-0.5 block truncate text-xs"><span aria-hidden="true" className="mr-1 text-subtle">→</span>{item.target.title}</span>
            </button>
          </li>)}</ol>
        </nav>
        {selected ? <>
          <section className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain px-4 py-4" aria-label="Selected relationship">
            <div className="mb-4 flex items-center justify-between gap-2">
              <p className="text-[11px] text-subtle">{index + 1} of {visible.length}</p>
              <div className="flex gap-1"><button type="button" aria-label="Previous suggestion" disabled={index === 0} onClick={() => move(index - 1)} className="min-h-9 rounded-md px-2 text-xs text-muted hover:bg-surface/50 disabled:opacity-30">↑</button><button type="button" aria-label="Next suggestion" disabled={index === visible.length - 1} onClick={() => move(index + 1)} className="min-h-9 rounded-md px-2 text-xs text-muted hover:bg-surface/50 disabled:opacity-30">↓</button></div>
            </div>
            <ArtifactPreview key={`${workspaceId}:${selected.source.key}`} workspaceId={workspaceId} artifact={selected.source} position="Source" />
            <p className="my-3 flex items-center gap-2 text-xs text-accent-bright"><span aria-hidden="true">↓</span>{label(selected.relationship_type)}</p>
            <ArtifactPreview key={`${workspaceId}:${selected.target.key}`} workspaceId={workspaceId} artifact={selected.target} position="Target" />
            <section className="mt-5 border-t border-border/25 pt-4">
              <h3 className="text-xs font-medium text-muted">Agent rationale</h3>
              <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-5 text-muted">{selected.evidence || "No explanation was provided for this suggestion."}</p>
              <p className="mt-2 text-[11px] leading-5 text-subtle">{Math.round(selected.confidence * 100)}% agent score · An estimate, not verification. Check the source text before deciding.</p>
            </section>
          </section>
          <footer className="shrink-0 border-t border-border/25 bg-background px-4 py-3">
            {canEdit ? <div className="flex items-center justify-between gap-3">
              <button type="button" disabled={busy !== null} onClick={() => void review("reject")} className="min-h-11 rounded-md px-3 text-xs text-muted hover:bg-surface/60 hover:text-foreground disabled:opacity-40 sm:min-h-9">{busy === "reject" ? "Rejecting…" : "Reject"}</button>
              <button type="button" disabled={busy !== null} onClick={() => void review("approve")} className="min-h-11 rounded-md bg-accent px-4 text-xs font-medium text-white hover:bg-accent-bright disabled:opacity-40 sm:min-h-9">{busy === "approve" ? "Approving…" : "Approve"}</button>
            </div> : <p className="text-xs text-subtle">You can inspect suggestions. You do not have permission to approve or reject them.</p>}
            <p className="mt-2 text-[11px] text-subtle">↑ ↓ or J K to navigate · Tab to reach actions</p>
          </footer>
        </> : null}
      </>}
  </aside>;
}
