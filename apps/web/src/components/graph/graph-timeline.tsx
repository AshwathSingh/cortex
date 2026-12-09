"use client";

import { useEffect, useRef, useState } from "react";

import { ApiError, apiRequest } from "@/lib/api";
import type {
  GraphTimelineEvent,
  GraphTimelineState,
  WorkspaceGraph,
} from "@/lib/api-types";

type TimelineList = { events: GraphTimelineEvent[] };
type Status = "idle" | "loading" | "ready" | "empty" | "error";

function changeCount(changes: { added: unknown[]; removed: unknown[]; updated: unknown[] }) {
  return `+${changes.added.length} / −${changes.removed.length} / ~${changes.updated.length}`;
}

export function GraphTimeline({
  workspaceId,
  onGraphChange,
}: {
  workspaceId: string;
  onGraphChange: (graph: WorkspaceGraph | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [events, setEvents] = useState<GraphTimelineEvent[]>([]);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [selectedState, setSelectedState] = useState<GraphTimelineState | null>(null);
  const request = useRef<AbortController | null>(null);
  const loadStarted = useRef(false);

  useEffect(() => {
    if (!open || loadStarted.current) return;
    loadStarted.current = true;
    const controller = new AbortController();
    request.current = controller;
    setStatus("loading");

    async function load() {
      try {
        const result = await apiRequest<TimelineList>(
          `/api/workspaces/${workspaceId}/graph/timeline`,
          { signal: controller.signal },
        );
        setEvents(result.events);
        if (result.events.length === 0) {
          setStatus("empty");
          return;
        }
        const latestIndex = result.events.length - 1;
        const snapshot = await apiRequest<GraphTimelineState>(
          `/api/workspaces/${workspaceId}/graph/timeline/${encodeURIComponent(result.events[latestIndex].event_id)}`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setSelectedIndex(latestIndex);
        setSelectedState(snapshot);
        onGraphChange(snapshot.graph);
        setStatus("ready");
      } catch (error) {
        if (controller.signal.aborted) return;
        setStatus("error");
        if (error instanceof ApiError && error.status === 401) {
          onGraphChange(null);
        }
      }
    }

    void load();
    return () => controller.abort();
  }, [onGraphChange, open, workspaceId]);

  useEffect(() => () => request.current?.abort(), []);

  async function selectEvent(index: number) {
    const event = events[index];
    if (!event) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setStatus("loading");
    try {
      const snapshot = await apiRequest<GraphTimelineState>(
        `/api/workspaces/${workspaceId}/graph/timeline/${encodeURIComponent(event.event_id)}`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      setSelectedIndex(index);
      setSelectedState(snapshot);
      onGraphChange(snapshot.graph);
      setStatus("ready");
    } catch {
      if (!controller.signal.aborted) setStatus("error");
    }
  }

  function closeTimeline() {
    request.current?.abort();
    loadStarted.current = false;
    setOpen(false);
    setStatus("idle");
    setEvents([]);
    setSelectedState(null);
    onGraphChange(null);
  }

  if (!open) {
    return (
      <div className="border-b border-[var(--cortex-graph-divider)] px-6 py-2">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="min-h-9 rounded-lg border border-border/45 px-3 text-xs font-medium text-muted hover:bg-surface hover:text-foreground"
        >
          View history
        </button>
      </div>
    );
  }

  const selectedEvent = events[selectedIndex];
  return (
    <section
      aria-label="Graph history timeline"
      className="border-b border-[var(--cortex-graph-divider)] bg-background/50 px-6 py-3"
    >
      <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
        <h2 className="text-sm font-semibold text-foreground">Graph history</h2>
        {status === "loading" && events.length === 0 ? (
          <p role="status" className="text-sm text-muted">Loading history…</p>
        ) : null}
        {status === "empty" ? (
          <p role="status" className="text-sm text-muted">
            No historical graph changes yet. Changes will appear here after the next graph update.
          </p>
        ) : null}
        {status === "error" ? (
          <p role="alert" className="text-sm text-rose-300">
            Unable to load graph history. Try again.
          </p>
        ) : null}
        {events.length > 0 ? (
          <>
            <label htmlFor="graph-history-slider" className="sr-only">
              Select historical graph state
            </label>
            <input
              id="graph-history-slider"
              aria-label="Historical graph state"
              type="range"
              min={0}
              max={events.length - 1}
              step={1}
              value={selectedIndex}
              onChange={(event) => void selectEvent(Number(event.currentTarget.value))}
              className="min-w-36 flex-1 accent-[var(--cortex-accent)]"
            />
            <span className="text-xs tabular-nums text-muted">
              {selectedIndex + 1} / {events.length}
            </span>
            {selectedEvent ? (
              <div className="min-w-48 text-xs text-muted" aria-live="polite">
                <p className="font-medium text-foreground">{selectedEvent.summary}</p>
                <p>{new Date(selectedEvent.occurred_at).toLocaleString()} · {selectedEvent.actor}</p>
              </div>
            ) : null}
            {selectedState ? (
              <p className="w-full text-xs text-muted" role="status">
                Nodes {changeCount(selectedState.diff.nodes)} · Edges {changeCount(selectedState.diff.edges)}
              </p>
            ) : null}
          </>
        ) : null}
        <button
          type="button"
          onClick={closeTimeline}
          className="ml-auto min-h-9 rounded-lg px-3 text-xs font-medium text-accent-bright hover:bg-accent/10"
        >
          Return to live graph
        </button>
      </div>
    </section>
  );
}
