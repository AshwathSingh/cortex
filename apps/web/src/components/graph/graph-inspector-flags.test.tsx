import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GraphInspector } from "@/components/graph/graph-inspector";
import type { WorkspaceFlag } from "@/lib/api-types";

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";

const FLAG: WorkspaceFlag = {
  id: "0123456789abcdef",
  rule: "STALE",
  label: "Out of date",
  severity: "HIGH",
  summary: "#12 Fix login redirect is still open but nothing has touched it for 1 year.",
  targets: [{ key: "Issue:12", type: "Issue", title: "Fix login redirect", url: null }],
  evidence: [],
  review: null,
};

function renderInspector(flags: WorkspaceFlag[]) {
  render(
    <GraphInspector
      selection={{ kind: "node", key: "Issue:12" }}
      state={{ kind: "loading" }}
      onClose={() => {}}
      flags={flags}
      workspaceId={WORKSPACE_ID}
    />,
  );
}

describe("GraphInspector flag notice (T-31.2)", () => {
  it("names the issue and links to it on the review dashboard", () => {
    renderInspector([FLAG]);

    expect(screen.getByRole("region", { name: "Flagged for review" })).toBeInTheDocument();
    expect(screen.getByText("Out of date · High priority")).toBeInTheDocument();
    expect(screen.getByText(FLAG.summary)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open in review queue" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}/review?flag=0123456789abcdef`,
    );
  });

  it("shows nothing for an unflagged node", () => {
    renderInspector([]);

    expect(screen.queryByRole("region", { name: "Flagged for review" })).not.toBeInTheDocument();
  });
});
