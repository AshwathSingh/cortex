import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ReviewQueue } from "@/components/review/review-queue";
import { WorkspaceProvider } from "@/components/workspaces/workspace-context";
import type { WorkspaceFlag, WorkspaceFlags, WorkspacePermission } from "@/lib/api-types";

/**
 * US-29 / US-30 / US-32: the review queue as a dashboard -- awaiting and
 * reviewed views, counts that match the screen, the evidence panel, and the
 * resolve / dismiss / undo actions an editor has and a viewer does not.
 */

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }) }));
vi.mock("@/components/review/contradiction-check", () => ({ ContradictionCheck: () => null }));

function flag(id: string, over: Partial<WorkspaceFlag> = {}): WorkspaceFlag {
  return {
    id,
    rule: "THIN",
    label: "Thinly supported",
    severity: "LOW",
    summary: `Finding ${id}`,
    targets: [{ key: `Issue:${id}`, type: "Issue", title: `Item ${id}`, url: null }],
    evidence: [{ label: "Description", detail: "empty", threshold: "Under 40 characters counts as no description" }],
    source: "rule",
    review: null,
    ...over,
  };
}

const RESOLVED = {
  decision: "resolved" as const,
  reason: null,
  reviewed_by_name: "Aryan",
  reviewed_at: new Date(Date.now() - 3_600_000).toISOString(),
};

function payload(flags: WorkspaceFlag[]): WorkspaceFlags {
  return { workspace_id: WORKSPACE_ID, generated_at: new Date().toISOString(), flags, truncated: false };
}

function json(body: unknown, status = 200) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Serves successive flag reads from `pages`; records every review call. */
function serve(pages: WorkspaceFlags[]) {
  let reads = 0;
  const calls: { url: string; method: string; body: unknown }[] = [];
  const fetchFn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.includes("/review")) {
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
      return Promise.resolve(method === "DELETE" ? new Response(null, { status: 204 }) : json({}));
    }
    const page = pages[Math.min(reads, pages.length - 1)];
    reads += 1;
    return Promise.resolve(json(page));
  });
  vi.stubGlobal("fetch", fetchFn);
  return calls;
}

function renderQueue(permissions: WorkspacePermission[] = ["sources.write"]) {
  return render(
    <WorkspaceProvider
      value={{
        workspaceId: WORKSPACE_ID,
        workspace: {
          id: WORKSPACE_ID,
          name: "Apollo",
          description: null,
          role: permissions.length ? "EDITOR" : "VIEWER",
          permissions,
          created_at: "2026-09-24T00:00:00Z",
        },
        user: null,
        isLoading: false,
        error: null,
      }}
    >
      <ReviewQueue workspaceId={WORKSPACE_ID} />
    </WorkspaceProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("US-29: the review dashboard", () => {
  it("lists every issue awaiting review with its type, severity and items", async () => {
    serve([payload([flag("a1", { severity: "HIGH" }), flag("a2"), flag("r1", { review: RESOLVED })])]);
    renderQueue();

    expect(await screen.findByRole("tab", { name: "Awaiting review (2)" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Reviewed (1)" })).toBeInTheDocument();
    expect(screen.getByText("2 awaiting review · 1 reviewed")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Review findings" });
    expect(within(list).getAllByRole("button")).toHaveLength(2);
    expect(within(list).queryByText("Finding r1")).not.toBeInTheDocument();
    expect(within(list).getAllByText("Thinly supported")).toHaveLength(2);
    expect(within(list).getByText("High priority")).toBeInTheDocument();
    expect(screen.getByText("Item a1")).toBeInTheDocument();
  });

  it("filters by high severity with a count that matches what is on screen", async () => {
    serve([payload([flag("h1", { severity: "HIGH" }), flag("h2", { severity: "HIGH" }), flag("l1")])]);
    renderQueue();
    const user = userEvent.setup();

    const priority = await screen.findByRole("combobox", { name: "Priority" });
    expect(within(priority).getByRole("option", { name: "High (2)" })).toBeInTheDocument();
    await user.selectOptions(priority, "HIGH");

    const rows = within(screen.getByRole("list", { name: "Review findings" })).getAllByRole("button");
    expect(rows).toHaveLength(2);
    expect(screen.getByText("Showing 2 of 3 awaiting review")).toBeInTheDocument();
  });

  it("says there is nothing left to review once everything has been reviewed", async () => {
    serve([payload([flag("r1", { review: RESOLVED }), flag("r2", { review: RESOLVED })])]);
    renderQueue();

    expect(await screen.findByText("Nothing left to review")).toBeInTheDocument();
    expect(screen.getByText("All 2 flagged issues in this workspace have been reviewed.")).toBeInTheDocument();
    expect(screen.queryByText("Nothing needs review")).not.toBeInTheDocument();
  });

  it("opens the finding the graph linked to", async () => {
    window.history.replaceState(null, "", `/workspaces/${WORKSPACE_ID}/review?flag=r1`);
    serve([payload([flag("a1"), flag("r1", { review: RESOLVED })])]);
    renderQueue();

    const reviewedTab = await screen.findByRole("tab", { name: "Reviewed (1)" });
    await waitFor(() => expect(reviewedTab).toHaveAttribute("aria-selected", "true"));
    expect(screen.getByRole("heading", { level: 3, name: "Finding r1" })).toBeInTheDocument();
  });
});

describe("US-30: the evidence panel", () => {
  it("shows each fact beside the threshold that raised it", async () => {
    serve([payload([flag("a1")])]);
    renderQueue();

    expect(await screen.findByText("Threshold: Under 40 characters counts as no description")).toBeInTheDocument();
  });

  it("shows Jev's reasoning and confidence for a contradiction", async () => {
    serve([payload([flag("c1", {
      rule: "CONTRADICTED",
      label: "Contradicted",
      source: "jev",
      summary: "Store sessions in Postgres and Move sessions to Redis contradict each other: they choose different options for that decision.",
      targets: [
        { key: "Issue:1", type: "Issue", title: "Store sessions in Postgres", url: null, present: true },
        { key: "PullRequest:2", type: "PullRequest", title: "Move sessions to Redis", url: null, present: true },
      ],
      evidence: [
        { label: "Jev's judgement", detail: "Contradiction, 88% likely", threshold: "Raised at 70% or more" },
        { label: "Different choice", detail: "They choose different options for that decision (90% likely)" },
      ],
    })])]);
    renderQueue();

    expect(await screen.findByText("Contradiction, 88% likely")).toBeInTheDocument();
    expect(screen.getByText("They choose different options for that decision (90% likely)")).toBeInTheDocument();
    expect(screen.getAllByText(/Found by Jev/).length).toBeGreaterThan(0);
    expect(screen.getByText("Store sessions in Postgres")).toBeInTheDocument();
    expect(screen.getByText("Move sessions to Redis")).toBeInTheDocument();
  });

  it("reports an item removed from the graph as gone instead of linking to it", async () => {
    serve([payload([flag("c1", {
      targets: [{ key: "PullRequest:2", type: "PullRequest", title: "Move sessions to Redis", url: "https://x.test/2", present: false }],
    })])]);
    renderQueue();

    expect(await screen.findByText("No longer in the graph")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Move sessions to Redis/ })).not.toBeInTheDocument();
  });
});

describe("US-32: resolving and dismissing", () => {
  it("resolves an issue, which leaves the awaiting list", async () => {
    const calls = serve([payload([flag("a1")]), payload([flag("a1", { review: RESOLVED })])]);
    renderQueue();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Resolve" }));

    await waitFor(() => expect(calls).toEqual([
      { url: `/api/workspaces/${WORKSPACE_ID}/flags/a1/review`, method: "POST", body: { decision: "resolved", reason: null } },
    ]));
    expect(await screen.findByText("Nothing left to review")).toBeInTheDocument();
    expect(screen.getByText("Marked as resolved.")).toBeInTheDocument();
  });

  it("dismisses with an optional reason", async () => {
    const calls = serve([payload([flag("a1")])]);
    renderQueue();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Dismiss…" }));
    await user.type(screen.getByLabelText(/Why is this being dismissed/), "Tracked elsewhere");
    await user.click(screen.getByRole("button", { name: "Dismiss issue" }));

    await waitFor(() => expect(calls[0]?.body).toEqual({ decision: "dismissed", reason: "Tracked elsewhere" }));
  });

  it("shows who reviewed an issue and lets an editor return it to the awaiting list", async () => {
    const calls = serve([payload([flag("r1", { review: { ...RESOLVED, decision: "dismissed", reason: "Duplicate" } })])]);
    renderQueue();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "View reviewed issues" }));
    expect(screen.getByText(/Dismissed by Aryan/)).toBeInTheDocument();
    expect(screen.getByText("“Duplicate”")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Return to awaiting review" }));

    await waitFor(() => expect(calls[0]).toEqual({
      url: `/api/workspaces/${WORKSPACE_ID}/flags/r1/review`, method: "DELETE", body: null,
    }));
  });

  it("lets a viewer read every issue and its evidence but offers no review actions", async () => {
    serve([payload([flag("a1")])]);
    renderQueue([]);

    expect(await screen.findByText("Threshold: Under 40 characters counts as no description")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resolve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Dismiss…" })).not.toBeInTheDocument();
  });
});
