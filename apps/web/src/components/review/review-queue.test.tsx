import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ReviewQueue } from "@/components/review/review-queue";
import type { WorkspaceFlag, WorkspaceFlags } from "@/lib/api-types";

/**
 * T-28.2: the review queue reading the Pruning Agent's real findings.
 *
 * This file replaces the placeholder suite that covered a hard-coded `items`
 * prop; that prop existed to hold the page's shape until there was something to
 * put in it, and US-28 is that something.
 */

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";

const { replace, routerMock } = vi.hoisted(() => {
  const replaceFn = vi.fn();
  return {
    replace: replaceFn,
    routerMock: { replace: replaceFn, push: vi.fn(), refresh: vi.fn() },
  };
});

vi.mock("next/navigation", () => ({ useRouter: () => routerMock }));
// The Jev check fetches its own status; it has its own suite.
vi.mock("@/components/review/contradiction-check", () => ({ ContradictionCheck: () => null }));

function flag(over: Partial<WorkspaceFlag> = {}): WorkspaceFlag {
  return {
    id: "flag-1",
    rule: "STALE",
    label: "Out of date",
    severity: "MEDIUM",
    summary: "#12 Fix login redirect is still open but nothing has touched it for 7 months.",
    targets: [
      {
        key: "Issue:12",
        type: "Issue",
        title: "Fix login redirect",
        url: "https://github.com/cortex/app/issues/12",
      },
    ],
    evidence: [
      { label: "Last activity", detail: "2026-04-01, 7 months ago" },
      { label: "State", detail: "open" },
    ],
    ...over,
  };
}

function payload(flags: WorkspaceFlag[], over: Partial<WorkspaceFlags> = {}): WorkspaceFlags {
  return {
    workspace_id: WORKSPACE_ID,
    generated_at: new Date(Date.now() - 30_000).toISOString(),
    flags,
    truncated: false,
    ...over,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockFlags(body: unknown, status = 200) {
  const fn = vi.fn((input: RequestInfo | URL) => {
    void input;
    return Promise.resolve(jsonResponse(body, status));
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

beforeEach(() => replace.mockClear());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ReviewQueue", () => {
  it("asks its own workspace for its findings", async () => {
    const fetchFn = mockFlags(payload([]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    await screen.findByText(/Nothing needs review/);

    expect(fetchFn.mock.calls.map(([url]) => String(url))).toEqual([
      `/api/workspaces/${WORKSPACE_ID}/flags`,
    ]);
  });

  it("says nothing needs review when nothing does", async () => {
    mockFlags(payload([]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByText(/Nothing needs review/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /review indexed sources/i }),
    ).toHaveAttribute("href", `/workspaces/${WORKSPACE_ID}/sources`);
  });

  it("shows a flag's summary and how serious it is (AC2)", async () => {
    mockFlags(payload([flag()]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByRole("heading", { name: flag().summary })).toBeInTheDocument();
    expect(within(screen.getByRole("article")).getByText("Out of date")).toBeInTheDocument();
    expect(within(screen.getByRole("article")).getByText("Medium priority")).toBeInTheDocument();
    expect(screen.getByText(/1 awaiting review · 0 reviewed/)).toBeInTheDocument();
  });

  it("shows the evidence that produced it (AC4)", async () => {
    mockFlags(payload([flag()]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    await screen.findByRole("heading", { name: flag().summary });

    expect(screen.getByText("Why this was flagged")).toBeInTheDocument();
    expect(screen.getByText("Last activity:")).toBeInTheDocument();
    expect(screen.getByText("2026-04-01, 7 months ago")).toBeInTheDocument();
  });

  it("links each flagged item to its source", async () => {
    mockFlags(payload([flag()]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    const link = await screen.findByRole("link", { name: /Fix login redirect/ });
    expect(link).toHaveAttribute(
      "href",
      "https://github.com/cortex/app/issues/12",
    );
  });

  it("still names an item that has nowhere to link to", async () => {
    mockFlags(
      payload([
        flag({
          targets: [
            { key: "Issue:12", type: "Issue", title: "No link here", url: null },
          ],
        }),
      ]),
    );
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByText("No link here")).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /No link here/ }),
    ).not.toBeInTheDocument();
  });

  it("names both items in a contradiction", async () => {
    mockFlags(
      payload([
        flag({
          rule: "CONTRADICTED",
          label: "Contradicted",
          severity: "HIGH",
          targets: [
            { key: "PullRequest:1", type: "PullRequest", title: "Fix login", url: null },
            { key: "Issue:2", type: "Issue", title: "fix login", url: null },
          ],
        }),
      ]),
    );
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    await screen.findByRole("heading", { name: flag().summary });
    expect(screen.getByText("Fix login")).toBeInTheDocument();
    expect(screen.getByText("fix login")).toBeInTheDocument();
    expect(within(screen.getByRole("article")).getByText("High priority")).toBeInTheDocument();
  });

  it("keeps the server's order instead of sorting again", async () => {
    mockFlags(
      payload([
        flag({ id: "a", severity: "HIGH", summary: "Worst." }),
        flag({ id: "b", severity: "LOW", summary: "Least bad." }),
      ]),
    );
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    await screen.findByRole("button", { name: "Worst." });
    const items = within(screen.getByRole("list", { name: "Review findings" })).getAllByRole("button");
    expect(items[0]).toHaveTextContent("Worst.");
    expect(items[1]).toHaveTextContent("Least bad.");
  });

  it("says when it last checked", async () => {
    mockFlags(payload([flag()]));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByText(/checked/)).toBeInTheDocument();
  });

  it("says when it could only see part of a large workspace", async () => {
    mockFlags(payload([flag()], { truncated: true }));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(
      await screen.findByText(/larger than one check can cover/),
    ).toBeInTheDocument();
  });

  it("re-runs the check on request", async () => {
    const fetchFn = mockFlags(payload([]));
    const user = userEvent.setup();
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    await screen.findByText(/Nothing needs review/);

    await user.click(screen.getByRole("button", { name: "Check again" }));

    await waitFor(() => expect(fetchFn.mock.calls.length).toBeGreaterThan(1));
  });

  it("does not report an empty queue when the check failed", async () => {
    /** "Nothing needs review" and "we could not look" are different answers. */
    mockFlags({ detail: "Graph database unavailable" }, 503);
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Graph database unavailable",
    );
    expect(screen.queryByText(/Nothing needs review/)).not.toBeInTheDocument();
  });

  it("can retry after a failure", async () => {
    let calls = 0;
    const fetchFn = vi.fn(() => {
      calls += 1;
      return Promise.resolve(
        calls === 1
          ? jsonResponse({ detail: "Graph database unavailable" }, 503)
          : jsonResponse(payload([])),
      );
    });
    vi.stubGlobal("fetch", fetchFn);
    const user = userEvent.setup();
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    await screen.findByRole("alert");

    await user.click(screen.getByRole("button", { name: /try again/i }));

    expect(await screen.findByText(/Nothing needs review/)).toBeInTheDocument();
  });

  it("sends an unauthenticated visitor to log in", async () => {
    mockFlags({ detail: "Not authenticated" }, 401);
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
  });
});


describe("review investigation workflow", () => {
  it("selects findings with keyboard and keeps their evidence paired", async () => {
    const first = flag({ id: "a", summary: "First finding", evidence: [{ label: "Reason", detail: "First evidence" }] });
    const second = flag({ id: "b", summary: "Second finding", evidence: [{ label: "Reason", detail: "Second evidence" }] });
    mockFlags(payload([first, second]));
    const user = userEvent.setup();
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    const row = await screen.findByRole("button", { name: "First finding" });
    expect(within(screen.getByRole("article")).getByText("First evidence")).toBeInTheDocument();
    row.focus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("button", { name: "Second finding" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Second finding" })).toHaveAttribute("aria-current", "true");
    expect(within(screen.getByRole("article")).getByText("Second evidence")).toBeInTheDocument();
    expect(screen.queryByText("First evidence")).not.toBeInTheDocument();
    await user.keyboard("k");
    expect(row).toHaveFocus();
    expect(within(screen.getByRole("article")).getByText("First evidence")).toBeInTheDocument();
  });

  it("combines search, type, and priority filters without a false all-clear", async () => {
    mockFlags(payload([
      flag({ id: "a", summary: "Login issue", rule: "STALE", severity: "MEDIUM" }),
      flag({ id: "b", summary: "Architecture mismatch", rule: "CONTRADICTED", severity: "HIGH" }),
    ]));
    const user = userEvent.setup();
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    await screen.findByRole("button", { name: "Login issue" });
    await user.type(screen.getByRole("searchbox", { name: "Search findings" }), "ARCHITECTURE");
    await user.selectOptions(screen.getByRole("combobox", { name: "Finding type" }), "CONTRADICTED");
    await user.selectOptions(screen.getByRole("combobox", { name: "Priority" }), "HIGH");
    expect(screen.getByRole("heading", { name: "Architecture mismatch" })).toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 2 awaiting review")).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Priority" }), "LOW");
    expect(screen.getByText("No findings match these filters.")).toBeInTheDocument();
    expect(screen.queryByText("Nothing needs review")).not.toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(within(screen.getByRole("list", { name: "Review findings" })).getAllByRole("button")).toHaveLength(2);
  });

  it("does not describe a partial empty check as a clear workspace", async () => {
    mockFlags(payload([], { truncated: true }));
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    expect(await screen.findByText("Check incomplete")).toBeInTheDocument();
    expect(screen.getByText("No findings in the checked portion")).toBeInTheDocument();
    expect(screen.queryByText("Nothing needs review")).not.toBeInTheDocument();
  });

  it("keeps selection during a refresh and falls back when that finding disappears", async () => {
    const first = flag({ id: "a", summary: "First finding" });
    const second = flag({ id: "b", summary: "Second finding" });
    let complete: ((response: Response) => void) | undefined;
    const fetchFn = vi.fn()
      .mockResolvedValueOnce(jsonResponse(payload([first, second])))
      .mockImplementationOnce(() => new Promise<Response>((resolve) => { complete = resolve; }))
      .mockResolvedValueOnce(jsonResponse(payload([first])));
    vi.stubGlobal("fetch", fetchFn);
    const user = userEvent.setup();
    render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    await user.click(await screen.findByRole("button", { name: "Second finding" }));
    await user.click(screen.getByRole("button", { name: "Check again" }));
    expect(screen.getByRole("button", { name: "Checking…" })).toBeDisabled();
    expect(screen.getByRole("heading", { name: "Second finding" })).toBeInTheDocument();
    await act(async () => complete?.(jsonResponse(payload([first, second]))));
    expect(screen.getByRole("heading", { name: "Second finding" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByRole("heading", { name: "First finding" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Second finding" })).not.toBeInTheDocument();
  });

  it("resets the queue's filters and selection when switching workspace", async () => {
    mockFlags(payload([flag({ summary: "Workspace finding" })]));
    const { rerender } = render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
    await screen.findByRole("button", { name: "Workspace finding" });
    fireEvent.change(screen.getByRole("searchbox", { name: "Search findings" }), { target: { value: "unmatched" } });
    expect(screen.getByText("No findings match these filters.")).toBeInTheDocument();
    rerender(<ReviewQueue workspaceId="another-workspace" />);
    expect(await screen.findByRole("button", { name: "Workspace finding" })).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search findings" })).toHaveValue("");
  });
});


it("moves through detail views and returns focus to the selected row", async () => {
  mockFlags(payload([
    flag({ id: "a", summary: "First finding" }),
    flag({ id: "b", summary: "Second finding" }),
  ]));
  const user = userEvent.setup();
  render(<ReviewQueue workspaceId={WORKSPACE_ID} />);
  await user.click(await screen.findByRole("button", { name: "First finding" }));
  expect(screen.getByRole("button", { name: "Previous finding" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Next finding" }));
  expect(screen.getByRole("heading", { name: "Second finding" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next finding" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: /Back to findings/ }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Second finding" })).toHaveFocus());
});
