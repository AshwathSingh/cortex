import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { GraphInspector } from "@/components/graph/graph-inspector";
import type { GraphEdgeDetails, GraphNodeDetails } from "@/lib/api-types";

const nodeDetails: GraphNodeDetails = {
  key: "PullRequest:20",
  id: 20,
  type: "PullRequest",
  title: "#3 Add graph details",
  content: "A detailed description of the change.",
  attributes: { state: "open", repo: "acme/repo" },
  origins: [{
    key: "PullRequest:20",
    type: "PullRequest",
    title: "#3 Add graph details",
    url: "https://github.com/acme/repo/pull/3",
    relationship: null,
    direction: null,
  }],
};

const edgeDetails: GraphEdgeDetails = {
  key: "Author:1|AUTHORED|PullRequest:20",
  type: "AUTHORED",
  title: "Authored",
  content: "Alice authored this pull request.",
  source: { ...nodeDetails, key: "Author:1", id: 1, type: "Author", title: "alice" },
  target: nodeDetails,
  attributes: {},
  origins: nodeDetails.origins,
};

describe("GraphInspector", () => {
  it("prioritizes the description and original source while collapsing metadata", () => {
    render(
      <GraphInspector
        selection={{ kind: "node", key: nodeDetails.key }}
        state={{ kind: "node", details: nodeDetails }}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { name: nodeDetails.title })).toBeInTheDocument();
    expect(screen.getByText(nodeDetails.content!)).toBeInTheDocument();
    expect(screen.getByText("pull request · open")).toBeVisible();
    expect(screen.queryByText("acme/repo")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open original" })).toHaveAttribute(
      "href", "https://github.com/acme/repo/pull/3",
    );
    expect(screen.getByRole("link", { name: "Open original" })).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("link", { name: "Open original" })).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("shows edge evidence and both endpoints", () => {
    render(
      <GraphInspector
        selection={{ kind: "edge", edge: { source: "Author:1", target: "PullRequest:20", type: "AUTHORED" } }}
        state={{ kind: "edge", details: edgeDetails }}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByText("Evidence")).toBeInTheDocument();
    expect(screen.getByText(edgeDetails.content)).toBeInTheDocument();
    expect(screen.getByText("alice")).toBeInTheDocument();
    expect(screen.getAllByText("#3 Add graph details")).toHaveLength(2);
  });

  it("reports loading and error states and closes on request", () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <GraphInspector
        selection={{ kind: "node", key: nodeDetails.key }}
        state={{ kind: "loading" }}
        onClose={onClose}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/loading graph details/i);
    fireEvent.click(screen.getByRole("button", { name: /close details/i }));
    expect(onClose).toHaveBeenCalledOnce();

    rerender(
      <GraphInspector
        selection={{ kind: "node", key: nodeDetails.key }}
        state={{ kind: "error", message: "Graph unavailable" }}
        onClose={onClose}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Evidence details unavailable for this node");
  });
});

it("navigates from an artifact to a connected artifact and its evidence", () => {
  const onNavigate = vi.fn();
  const edge = { source: nodeDetails.key, target: "Issue:9", type: "REFERENCES" };
  render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "node", details: nodeDetails }} onClose={vi.fn()} onNavigate={onNavigate} connections={[{ node: { key: "Issue:9", id: 9, type: "Issue", title: "Fix restart", url: null, state: "open", repo: null, number: 9 }, edge, outgoing: true }]} />);
  expect(screen.queryByRole("button", { name: "Fix restart" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Connections (1)" }));
  fireEvent.click(screen.getByRole("button", { name: "Fix restart" }));
  expect(onNavigate).toHaveBeenLastCalledWith({ kind: "node", key: "Issue:9" });
  fireEvent.click(screen.getByRole("button", { name: /View relationship evidence for Fix restart/ }));
  expect(onNavigate).toHaveBeenLastCalledWith({ kind: "edge", edge });
});

it("keeps full content and technical metadata behind disclosures", () => {
  const content = "Evidence ".repeat(200);
  render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "node", details: { ...nodeDetails, content, attributes: { ...nodeDetails.attributes, content_hash: "abc" } } }} onClose={vi.fn()} />);
  expect(screen.queryByText(content.trim())).not.toBeInTheDocument();
  expect(screen.queryByText("abc")).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Description" }).textContent!.length).toBeLessThan(360);
  fireEvent.click(screen.getByRole("button", { name: "Read full content" }));
  expect(screen.getByText(content.trim())).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Show less" }));
  expect(screen.queryByText(content.trim())).not.toBeInTheDocument();
});

it("keeps discussion accessible when details fail and supports keyboard tabs", () => {
  render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "error", message: "Unavailable" }} onClose={vi.fn()}><label>Reply<input /></label></GraphInspector>);
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  fireEvent.keyDown(screen.getByRole("tab", { name: "Overview" }), { key: "End" });
  expect(screen.getByRole("tab", { name: "Discussion" })).toHaveFocus();
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Keep my draft" } });
  fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
  expect(screen.getByRole("alert")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Discussion" }));
  expect(screen.getByRole("textbox")).toHaveValue("Keep my draft");
});

it("resets to overview when a different artifact is selected", () => {
  const { rerender } = render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "node", details: nodeDetails }} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("tab", { name: "Connections (0)" }));
  rerender(<GraphInspector selection={{ kind: "node", key: "Issue:9" }} state={{ kind: "loading" }} onClose={vi.fn()} />);
  expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("status")).toBeVisible();
});


it("only renders approved scalar metadata, even after More details is expanded", () => {
  const privateAttributes = {
    id: "11111111-2222-4333-8444-555555555555", workspace_id: "private-workspace",
    connection_id: "private-connection", source_ref: "private-provider-ref",
    api_key: "private-api-key", access_token: "private-access-token", email: "private@example.test",
    content_hash: "private-content-hash", analysis_hash: "private-analysis-hash",
    nested: { secret: "private-nested-secret" }, new_provider_field: "private-future-field",
    priority: { token: "private-nested-priority" },
  };
  const { container } = render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "node", details: { ...nodeDetails, attributes: { ...privateAttributes, state: "open", format: "pdf", section_count: 3, updated_at: "2026-12-05T10:00:00Z" } } }} onClose={vi.fn()} />);
  fireEvent.click(screen.getByText("More details"));
  expect(screen.getByText("pdf")).toBeVisible();
  expect(screen.getByText("3")).toBeVisible();
  for (const value of Object.values(privateAttributes)) {
    if (typeof value === "string") expect(container.textContent).not.toContain(value);
  }
  expect(container.textContent).not.toContain("private-nested");
});


it("preserves short structured source text without requiring expansion", () => {
  const content = "# Deployment\nif ready:\n    deploy()\nrollback()";
  render(<GraphInspector selection={{ kind: "node", key: nodeDetails.key }} state={{ kind: "node", details: { ...nodeDetails, content } }} onClose={vi.fn()} />);
  const text = screen.getByRole("region", { name: "Description" }).querySelector("p")!;
  expect(text.textContent).toBe(content);
  expect(text).toHaveClass("whitespace-pre-wrap");
});

it("shows Jira assignees while excluding credentials", () => {
  render(<GraphInspector selection={{ kind: "node", key: "JiraIssue:jira/123" }} state={{ kind: "node", details: { ...nodeDetails, type: "JiraIssue", attributes: { assignee: "Alex Smith", access_token: "private-token" } } }} onClose={vi.fn()} />);
  fireEvent.click(screen.getByText("More details"));
  expect(screen.getByText("Alex Smith")).toBeVisible();
  expect(screen.queryByText("private-token")).not.toBeInTheDocument();
});

it.each([
  { type: "AGENT_RELATIONSHIP", attributes: {}, inferred: true },
  { type: "AGENT_RELATIONSHIP", attributes: { origin: "manual" }, inferred: false },
  { type: "REFERENCES", attributes: { origin: "agent" }, inferred: true },
  { type: "REFERENCES", attributes: {}, inferred: false },
])("labels inferred relationships consistently: $type $attributes", ({ type, attributes, inferred }) => {
  const details = { ...edgeDetails, type, attributes, origins: [] };
  render(<GraphInspector selection={{ kind: "edge", edge: { source: "Author:1", target: "PullRequest:20", type } }} state={{ kind: "edge", details }} onClose={vi.fn()} />);
  expect(screen.queryByText("Relationship · Auto-detected") !== null).toBe(inferred);
  const disclosure = screen.queryByText("More details");
  if (disclosure) fireEvent.click(disclosure);
  if (inferred) {
    expect(screen.getByText("Auto-detected · confidence is an estimate.")).toBeVisible();
  } else {
    expect(screen.queryByText("Auto-detected · confidence is an estimate.")).not.toBeInTheDocument();
  }
});
