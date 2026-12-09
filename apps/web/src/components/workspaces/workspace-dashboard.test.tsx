import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WorkspaceDashboard } from "@/components/workspaces/workspace-dashboard";
import type { WorkspaceDashboardMetrics } from "@/lib/api-types";

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";

vi.mock("@/components/workspaces/workspace-context", () => ({
  useWorkspace: () => ({ workspace: { name: "Platform" } }),
}));

function metrics(overrides: Partial<WorkspaceDashboardMetrics> = {}): WorkspaceDashboardMetrics {
  return {
    workspace_id: WORKSPACE_ID,
    total_nodes: 12,
    total_edges: 8,
    active_flags: 2,
    connected_sources: 3,
    flags_truncated: false,
    generated_at: "2026-12-08T12:00:00Z",
    ...overrides,
  };
}

function response(body: WorkspaceDashboardMetrics) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function cardValue(label: string) {
  const heading = screen.getByRole("heading", { name: label });
  const article = heading.closest("article");
  if (!article) throw new Error(`Missing metric card for ${label}`);
  return within(article).getByText(/\d/);
}

afterEach(() => vi.unstubAllGlobals());

describe("WorkspaceDashboard", () => {
  it("shows graph, flag, and source metrics and refreshes them on demand", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(response(metrics()))
      .mockResolvedValueOnce(response(metrics({ total_nodes: 19, active_flags: 0 })));
    vi.stubGlobal("fetch", fetchMock);

    render(<WorkspaceDashboard workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByRole("heading", { name: "Platform" })).toBeInTheDocument();
    expect(cardValue("Graph nodes")).toHaveTextContent("12");
    expect(cardValue("Connections")).toHaveTextContent("8");
    expect(cardValue("Active flags")).toHaveTextContent("2");
    expect(cardValue("Connected sources")).toHaveTextContent("3");
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/workspaces/${WORKSPACE_ID}/dashboard`,
      expect.objectContaining({ credentials: "same-origin" }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Refresh stats" }));
    await waitFor(() => expect(cardValue("Graph nodes")).toHaveTextContent("19"));
    expect(cardValue("Active flags")).toHaveTextContent("0");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("renders all zero metrics cleanly for an empty workspace", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(response(metrics({
      total_nodes: 0,
      total_edges: 0,
      active_flags: 0,
      connected_sources: 0,
    })))));

    render(<WorkspaceDashboard workspaceId={WORKSPACE_ID} />);

    expect(await screen.findAllByText("0", { selector: "p" })).toHaveLength(4);
    expect(cardValue("Graph nodes")).toHaveTextContent("0");
    expect(cardValue("Connections")).toHaveTextContent("0");
    expect(cardValue("Active flags")).toHaveTextContent("0");
    expect(cardValue("Connected sources")).toHaveTextContent("0");
    expect(screen.getByRole("link", { name: "Open graph" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}/graph`,
    );
  });
});
