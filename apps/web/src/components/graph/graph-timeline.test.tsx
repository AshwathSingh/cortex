import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GraphTimeline } from "@/components/graph/graph-timeline";
import type { GraphTimelineEvent, GraphTimelineState, WorkspaceGraph } from "@/lib/api-types";

const workspaceId = "ccccccc0-0000-4000-8000-00000000c0de";

function graph(title: string): WorkspaceGraph {
  return {
    workspace_id: workspaceId,
    nodes: [{ key: "Issue:1", id: 1, type: "Issue", title, url: null, state: null, repo: null, number: null }],
    edges: [],
    truncated: false,
  };
}

const events: GraphTimelineEvent[] = [
  { event_id: "event-old", occurred_at: "2026-12-08T10:00:00Z", actor: "user:1", action: "source.synced", summary: "Added first issue" },
  { event_id: "event-new", occurred_at: "2026-12-08T11:00:00Z", actor: "user:2", action: "source.synced", summary: "Updated issue" },
];

function snapshot(event: GraphTimelineEvent, title: string): GraphTimelineState {
  return {
    event,
    graph: graph(title),
    diff: {
      nodes: { added: [], removed: [], updated: [] },
      edges: { added: [], removed: [], updated: [] },
    },
  };
}

function response(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("GraphTimeline", () => {
  it("scrubs to an exact event snapshot and updates the displayed graph", async () => {
    const onGraphChange = vi.fn();
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/graph/timeline")) return Promise.resolve(response({ events }));
      if (url.endsWith("event-new")) return Promise.resolve(response(snapshot(events[1], "Issue after update")));
      return Promise.resolve(response(snapshot(events[0], "Issue before update")));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<GraphTimeline workspaceId={workspaceId} onGraphChange={onGraphChange} />);
    fireEvent.click(screen.getByRole("button", { name: "View history" }));

    expect(await screen.findByText("Updated issue")).toBeInTheDocument();
    await waitFor(() => expect(onGraphChange).toHaveBeenCalledWith(graph("Issue after update")));

    fireEvent.change(screen.getByRole("slider", { name: "Historical graph state" }), { target: { value: "0" } });

    await waitFor(() => expect(onGraphChange).toHaveBeenLastCalledWith(graph("Issue before update")));
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/workspaces/${workspaceId}/graph/timeline/event-old`,
      expect.objectContaining({ credentials: "same-origin" }),
    );
  });

  it("shows a calm empty state when no graph changes have been recorded", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(response({ events: [] }))));
    render(<GraphTimeline workspaceId={workspaceId} onGraphChange={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "View history" }));

    expect(await screen.findByText(/No historical graph changes yet/)).toBeInTheDocument();
  });
});
