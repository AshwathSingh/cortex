import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SourceInventory } from "@/components/sources/source-inventory";
import { WorkspaceProvider } from "@/components/workspaces/workspace-context";
import type { WorkspaceRole, WorkspaceSource } from "@/lib/api-types";

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";

/** Relative to the clock, so "5 min ago" does not depend on a fixed date. */
function minutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

function source(over: Partial<WorkspaceSource> = {}): WorkspaceSource {
  return {
    repo: "openai/cortex",
    kind: "github",
    status: "SUCCESS",
    pull_requests: 8,
    issues: 3,
    total_items: 11,
    sections: 0,
    channels: 0,
    messages: 0,
    display_name: null,
    last_attempted_at: minutesAgo(5),
    last_synced_at: minutesAgo(5),
    last_error: null,
    last_error_code: null,
    last_synced_by: "11111111-0000-4000-8000-000000000001",
    last_synced_by_name: "Ashwath",
    ...over,
  };
}

function renderInventory(role: WorkspaceRole = "OWNER") {
  return render(
    <WorkspaceProvider
      value={{
        workspaceId: WORKSPACE_ID,
        workspace: {
          id: WORKSPACE_ID,
          name: "Cortex",
          description: null,
          role,
          // The UI reads permissions, not the role name (US-21 custom roles).
          permissions: role === "VIEWER" ? [] : ["sources.write"],
          created_at: "2026-09-24T00:00:00Z",
        },
        user: null,
        isLoading: false,
        error: null,
      }}
    >
      <SourceInventory workspaceId={WORKSPACE_ID} />
    </WorkspaceProvider>,
  );
}

const { replace, routerMock } = vi.hoisted(() => {
  const replaceFn = vi.fn();
  return {
    replace: replaceFn,
    routerMock: { replace: replaceFn, push: vi.fn(), refresh: vi.fn() },
  };
});

vi.mock("next/navigation", () => ({ useRouter: () => routerMock }));

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Answer the source list with `body` and every other endpoint with an empty
 * array.
 *
 * A fresh Response per call, not one shared instance: a Response body can only
 * be read once, so a single object silently fails the second reader -- and the
 * page makes two requests now that T-12.2 polls for failures as well.
 */
const SOURCE_OPTIONS = {
  can_manage_sources: true,
  providers: ["github", "upload", "slack", "discord"].map((kind) => ({
    kind,
    available: true,
    reason: null,
  })),
};

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn((input: RequestInfo | URL) =>
    Promise.resolve(
      String(input).endsWith("/sources")
        ? jsonResponse(body, status)
        : String(input).endsWith("/jira")
          ? jsonResponse(null)
        : jsonResponse(
            String(input).endsWith("/sources/options") ? SOURCE_OPTIONS : [],
          ),
    ),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

const INGESTED = { repo: "openai/cortex", pull_requests: 8, issues: 3 };

/**
 * Routes the endpoints the page uses: successive GETs of the source list walk
 * `pages` (the last one repeats, so polling settles), the re-sync POST goes to
 * `onIngest`, and the chat-connections read answers empty -- `ChatConnections`
 * has its own tests.
 */
function mockApi(
  pages: WorkspaceSource[][],
  onIngest: () => Promise<Response> = () =>
    Promise.resolve(jsonResponse(INGESTED)),
) {
  let reads = 0;
  const fn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") return onIngest();
    if (String(input).endsWith("/uploads")) {
      return Promise.resolve(
        jsonResponse({
          filename: "prd.md",
          format: "text",
          sections: 1,
          replaced: false,
        }),
      );
    }
    if (String(input).endsWith("/sources/options"))
      return Promise.resolve(jsonResponse(SOURCE_OPTIONS));
    // No Jira connection; `JiraConnect` has its own tests.
    if (String(input).endsWith("/jira")) return Promise.resolve(jsonResponse(null));
    // Everything else the page reads -- chat connections, failure polling --
    // answers empty; each has tests of its own.
    if (!String(input).endsWith("/sources"))
      return Promise.resolve(jsonResponse([]));
    const page = pages[Math.min(reads, pages.length - 1)];
    reads += 1;
    return Promise.resolve(jsonResponse(page));
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

function sourceReads(fetchFn: ReturnType<typeof mockApi>) {
  return fetchFn.mock.calls.filter(([url]) => String(url).endsWith("/sources"));
}

/** Advance fake timers inside act, so React flushes what the poll loaded. */
async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => replace.mockClear());
afterEach(() => vi.unstubAllGlobals());

describe("SourceInventory", () => {
  it("loads only the active workspace's source inventory", async () => {
    const fetchFn = mockFetch(200, []);
    renderInventory();
    await screen.findByText(/connect your first source/i);
    // Found rather than indexed: the page also polls for failures (T-12.2) and
    // the order the two effects run in is React's business, not this test's.
    expect(fetchFn.mock.calls.map(([url]) => String(url))).toContain(
      `/api/workspaces/${WORKSPACE_ID}/sources`,
    );
  });

  it("shows connected repositories and their indexed counts", async () => {
    mockFetch(200, [source()]);
    renderInventory();
    const repository = await screen.findByRole("link", {
      name: /openai\/cortex/i,
    });
    expect(repository).toHaveAttribute(
      "href",
      "https://github.com/openai/cortex",
    );
    expect(screen.getByText("1 source · 11 items indexed")).toBeInTheDocument();

    const row = repository.closest("li");
    expect(row).toHaveClass(
      "lg:grid-cols-[minmax(0,1fr)_auto]",
      "lg:items-center",
    );
    expect(row).not.toHaveClass("sm:grid-cols-[minmax(0,1fr)_auto]");

    const actions = screen.getByRole("button", {
      name: /re-sync openai\/cortex/i,
    }).parentElement;
    expect(actions).toHaveClass("flex-wrap", "lg:justify-end");
  });

  // US-10 acceptance criteria.
  it("marks a successfully indexed source as connected, with when and who", async () => {
    mockFetch(200, [source()]);
    renderInventory();

    expect(within(await screen.findByRole("list", { name: "Indexed sources" })).getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("Synced 5 min ago by Ashwath")).toBeInTheDocument();
  });

  it("flags a source whose ingestion failed", async () => {
    mockFetch(200, [
      source({
        status: "FAILED",
        total_items: 0,
        pull_requests: 0,
        issues: 0,
        last_synced_at: null,
        last_synced_by: null,
        last_synced_by_name: null,
        last_error: "Repository openai/cortex not found or not accessible",
      }),
    ]);
    renderInventory();

    expect(within(await screen.findByRole("list", { name: "Indexed sources" })).getByText("Needs attention")).toBeInTheDocument();
    expect(
      screen.getByText("Repository openai/cortex not found or not accessible"),
    ).toBeInTheDocument();
    expect(screen.getByText("Never synced")).toBeInTheDocument();
    // A failed ingestion writes nothing, so the source is listed with no items.
    expect(screen.getByText("1 source · 0 items indexed")).toBeInTheDocument();
  });

  it("flags a failing source that is still showing older data", async () => {
    mockFetch(200, [
      source({
        status: "FAILED",
        last_synced_at: minutesAgo(3 * 24 * 60),
        last_error: "GitHub rate limit reached",
      }),
    ]);
    renderInventory();

    expect(within(await screen.findByRole("list", { name: "Indexed sources" })).getByText("Needs attention")).toBeInTheDocument();
    expect(
      screen.getByText("Synced 3 days ago by Ashwath"),
    ).toBeInTheDocument();
  });

  it("shows an in-progress source as syncing", async () => {
    mockFetch(200, [
      source({
        status: "PENDING",
        last_synced_at: null,
        last_synced_by_name: null,
      }),
    ]);
    renderInventory();

    expect(await screen.findByText("Syncing…")).toBeInTheDocument();
  });

  it("lists a repo ingested before sync state was recorded, without a timestamp", async () => {
    mockFetch(200, [
      source({
        last_attempted_at: null,
        last_synced_at: null,
        last_synced_by: null,
        last_synced_by_name: null,
      }),
    ]);
    renderInventory();

    expect(within(await screen.findByRole("list", { name: "Indexed sources" })).getByText("Connected")).toBeInTheDocument();
    expect(screen.queryByText(/synced/i)).not.toBeInTheDocument();
  });

  it("offers repository ingestion in an empty workspace", async () => {
    mockFetch(200, []);
    renderInventory();
    expect(
      await screen.findByRole("link", { name: /add repository/i }),
    ).toHaveAttribute("href", `/workspaces/${WORKSPACE_ID}/ingest`);
  });

  it("keeps repository actions read-only for viewers", async () => {
    mockFetch(200, []);
    renderInventory("VIEWER");

    expect(
      await screen.findByText(/no indexed sources yet/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/ask a member with source management access/i),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /add repository/i }),
    ).not.toBeInTheDocument();
  });

  it("shows access errors and can retry", async () => {
    // Routed by URL rather than by call order: the page also reads chat
    // connections and polls for failures (T-12.2), so "the first request" is no
    // longer the source list.
    let listReads = 0;
    const fetchFn = vi.fn((input: RequestInfo | URL) => {
      if (!String(input).endsWith("/sources")) {
        return Promise.resolve(
          jsonResponse(
            String(input).endsWith("/sources/options")
              ? SOURCE_OPTIONS
              : String(input).endsWith("/jira")
                ? null
                : [],
          ),
        );
      }
      listReads += 1;
      return Promise.resolve(
        listReads === 1
          ? jsonResponse({ detail: "Workspace access denied" }, 403)
          : jsonResponse([]),
      );
    });
    vi.stubGlobal("fetch", fetchFn);
    const user = userEvent.setup();
    renderInventory();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /access denied/i,
    );
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(
      await screen.findByText(/connect your first source/i),
    ).toBeInTheDocument();
    expect(listReads).toBe(2);
  });

  it("renders a Slack source by its team name with chat counts", async () => {
    mockApi([
      [
        source({
          kind: "slack",
          repo: "T0ACME",
          display_name: "Acme",
          pull_requests: 0,
          issues: 0,
          channels: 2,
          messages: 30,
          total_items: 32,
        }),
      ],
    ]);
    renderInventory();

    // The team id is the data_sources key, not something a reader recognises.
    expect(await screen.findByText("Acme")).toBeInTheDocument();
    expect(screen.queryByText("T0ACME")).not.toBeInTheDocument();
    expect(screen.getByText("Channels")).toBeInTheDocument();
    expect(screen.getByText("Messages")).toBeInTheDocument();
    expect(screen.queryByText("Pull requests")).not.toBeInTheDocument();
    // Slack has no addressable team URL, so the title is not a link.
    expect(
      screen.queryByRole("link", { name: /Acme/ }),
    ).not.toBeInTheDocument();
  });

  it("offers Re-sync only for repositories", async () => {
    // A chat re-sync needs channels chosen again, so the row cannot do it.
    mockApi([
      [
        source({ kind: "slack", repo: "T0ACME", display_name: "Acme" }),
        source(),
      ],
    ]);
    renderInventory();

    expect(
      await screen.findByRole("button", { name: /re-sync openai\/cortex/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /re-sync acme/i }),
    ).not.toBeInTheDocument();
  });

  it("renders an uploaded document by its filename with its section count", async () => {
    mockApi([
      [
        source({
          kind: "upload",
          repo: "prd.md",
          display_name: "prd.md",
          pull_requests: 0,
          issues: 0,
          sections: 4,
          total_items: 5,
        }),
      ],
    ]);
    renderInventory();

    expect(await screen.findByText("prd.md")).toBeInTheDocument();
    expect(screen.getByText("Sections")).toBeInTheDocument();
    expect(screen.queryByText("Pull requests")).not.toBeInTheDocument();
    // The file was read and discarded, so the title is not a link.
    expect(
      screen.queryByRole("link", { name: /prd\.md/ }),
    ).not.toBeInTheDocument();
  });

  it("offers Re-sync only for repositories", async () => {
    // A document is re-indexed by uploading it again, not from its row.
    mockApi([
      [
        source({ kind: "upload", repo: "prd.md", display_name: "prd.md" }),
        source(),
      ],
    ]);
    renderInventory();

    expect(
      await screen.findByRole("button", { name: /re-sync openai\/cortex/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /re-sync prd\.md/i }),
    ).not.toBeInTheDocument();
  });

  it("offers the upload zone to a member who can add sources", async () => {
    mockApi([[source()]]);
    renderInventory();

    expect(
      await screen.findByText(/Drop files here, or choose files/),
    ).toBeInTheDocument();
  });

  it("does not offer the upload zone to a viewer", async () => {
    mockApi([[source()]]);
    renderInventory("VIEWER");

    await screen.findByText("openai/cortex");
    expect(
      screen.queryByText(/Drop files here, or choose files/),
    ).not.toBeInTheDocument();
  });

  // Re-syncing a connected source, and polling while one is mid-ingestion.
  it("re-syncs a connected repository without re-entering its URL", async () => {
    const fetchFn = mockApi([[source()]]);
    renderInventory();

    fireEvent.click(
      await screen.findByRole("button", { name: /re-sync openai\/cortex/i }),
    );

    await waitFor(() =>
      expect(fetchFn).toHaveBeenCalledWith(
        "/api/ingest/github",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    const post = fetchFn.mock.calls.find(
      ([url]) => String(url) === "/api/ingest/github",
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      repo_url: "https://github.com/openai/cortex",
      workspace_id: WORKSPACE_ID,
    });
  });

  it("syncs a Jira site from its stored connection, sending no URL", async () => {
    const site = "https://acme.atlassian.net";
    const fetchFn = mockApi([
      [source({ repo: site, kind: "jira", issues: 5, total_items: 5 })],
    ]);
    renderInventory();

    fireEvent.click(
      await screen.findByRole("button", { name: /sync acme.atlassian.net now/i }),
    );

    await waitFor(() =>
      expect(fetchFn).toHaveBeenCalledWith(
        "/api/ingest/jira",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    const post = fetchFn.mock.calls.find(
      ([url]) => String(url) === "/api/ingest/jira",
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      workspace_id: WORKSPACE_ID,
    });
  });

  it("shows the row as syncing until the re-sync finishes, then refreshes it", async () => {
    let finish: (() => void) | undefined;
    const inFlight = new Promise<Response>((resolve) => {
      finish = () => resolve(jsonResponse(INGESTED));
    });
    const fetchFn = mockApi(
      [[source()], [source({ last_synced_at: minutesAgo(0) })]],
      () => inFlight,
    );
    renderInventory();

    fireEvent.click(await screen.findByRole("button", { name: /re-sync/i }));

    expect(await screen.findByText("Syncing…")).toBeInTheDocument();
    // One ingestion at a time: it shares the workspace's GitHub rate limit.
    expect(screen.getByRole("button", { name: /re-sync/i })).toBeDisabled();

    finish?.();

    expect(
      await screen.findByText("Synced just now by Ashwath"),
    ).toBeInTheDocument();
    expect(sourceReads(fetchFn)).toHaveLength(2);
    expect(screen.getByRole("button", { name: /re-sync/i })).toBeEnabled();
  });

  it("surfaces a re-sync that never reached the server", async () => {
    mockApi([[source()]], () =>
      Promise.reject(new TypeError("Failed to fetch")),
    );
    renderInventory();

    fireEvent.click(await screen.findByRole("button", { name: /re-sync/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /could not re-sync openai\/cortex/i,
    );
  });

  it("offers no re-sync to viewers", async () => {
    mockApi([[source()]]);
    renderInventory("VIEWER");

    await screen.findByRole("link", { name: /openai\/cortex/i });
    expect(
      screen.queryByRole("button", { name: /re-sync/i }),
    ).not.toBeInTheDocument();
  });

  it("polls while a source is mid-ingestion and stops once it settles", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = mockApi([
        [source({ status: "PENDING", last_synced_at: null })],
        [source()],
      ]);
      renderInventory();
      await tick();

      expect(screen.getByText("Syncing…")).toBeInTheDocument();
      expect(sourceReads(fetchFn)).toHaveLength(1);

      await tick(5_000);

      expect(sourceReads(fetchFn)).toHaveLength(2);
      expect(within(screen.getByRole("list", { name: "Indexed sources" })).getByText("Connected")).toBeInTheDocument();

      // Nothing is pending any more, so the interval is torn down.
      await tick(60_000);
      expect(sourceReads(fetchFn)).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not poll a settled source list", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = mockApi([[source()]]);
      renderInventory();
      await tick();
      await tick(60_000);

      expect(sourceReads(fetchFn)).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("redirects unauthenticated users to login", async () => {
    mockFetch(401, { detail: "Not authenticated" });
    renderInventory();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
  });
});

it("opens source removal and restores focus on cancel", async () => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value() {
      this.setAttribute("open", "");
    },
  });
  Object.defineProperty(HTMLDialogElement.prototype, "close", {
    configurable: true,
    value() {
      this.removeAttribute("open");
    },
  });
  mockFetch(200, [source()]);
  renderInventory();
  const trigger = await screen.findByRole("button", {
    name: "Remove openai/cortex",
  });
  await userEvent.click(trigger);
  expect(screen.getByRole("dialog", { name: "Remove source?" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await waitFor(() => expect(trigger).toHaveFocus());
});
it("offers no removal controls without sources.write", async () => {
  mockFetch(200, [
    source(),
    source({ kind: "slack", repo: "T123", display_name: "Team" }),
  ]);
  renderInventory("VIEWER");
  await screen.findByText("openai/cortex");
  expect(
    screen.queryByRole("button", { name: /Remove/ }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Manage channels" }),
  ).not.toBeInTheDocument();
});
it("removes a source and announces success", async () => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
    configurable: true,
    value() {
      this.setAttribute("open", "");
    },
  });
  Object.defineProperty(HTMLDialogElement.prototype, "close", {
    configurable: true,
    value() {
      this.removeAttribute("open");
    },
  });
  let deleted = false;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "DELETE") {
        deleted = true;
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(
        jsonResponse(
          String(input).endsWith("/sources")
            ? deleted
              ? []
              : [source()]
            : String(input).endsWith("/sources/options")
              ? SOURCE_OPTIONS
              : String(input).endsWith("/jira")
                ? null
                : [],
        ),
      );
    }),
  );
  renderInventory();
  await userEvent.click(
    await screen.findByRole("button", { name: "Remove openai/cortex" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Remove source" }));
  expect(
    await screen.findByText("openai/cortex was removed from this workspace."),
  ).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "Remove openai/cortex" }),
  ).not.toBeInTheDocument();
  expect(routerMock.refresh).toHaveBeenCalled();
});

it("uses the unified chooser as the primary Add source destination", async () => {
  mockFetch(200, [source()]);
  renderInventory();
  expect(
    await screen.findByRole("link", { name: "Add source" }),
  ).toHaveAttribute("href", `/workspaces/${WORKSPACE_ID}/sources/new`);
});

it("presents repositories, documents and both chat providers when empty", async () => {
  mockFetch(200, []);
  renderInventory();
  expect(
    await screen.findByRole("link", { name: "Upload a document" }),
  ).toBeVisible();
  for (const name of [
    "GitHub repository",
    "Document upload",
    "Slack",
    "Discord",
  ]) {
    expect(screen.getByRole("heading", { name })).toBeVisible();
  }
});

it("focuses the requested source control after asynchronous loading", async () => {
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: scroll,
  });
  window.history.replaceState(null, "", "#documents");
  try {
    mockFetch(200, []);
    renderInventory();
    await waitFor(() =>
      expect(document.getElementById("documents")).toHaveFocus(),
    );
    expect(scroll).toHaveBeenCalled();
  } finally {
    window.history.replaceState(null, "", window.location.pathname);
    delete (HTMLElement.prototype as Partial<HTMLElement>).scrollIntoView;
  }
});


describe("source inventory filters", () => {
  it("clears one applied filter while preserving the other", async () => {
    const user = userEvent.setup();
    mockFetch(200, [source({ repo: "acme/platform", status: "FAILED" }), source({ kind: "upload", repo: "decision.txt", status: "FAILED" })]);
    renderInventory("VIEWER");
    const inventory = await screen.findByRole("list", { name: "Indexed sources" });
    await user.click(screen.getByRole("combobox", { name: "Source provider: All providers" }));
    await user.click(screen.getByRole("option", { name: "Documents" }));
    await user.click(screen.getByRole("combobox", { name: "Source status: All statuses" }));
    await user.click(screen.getByRole("option", { name: "Needs attention" }));
    expect(within(inventory).getAllByRole("listitem")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Clear source provider filter" }));
    expect(within(inventory).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("combobox", { name: "Source status: Needs attention" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear source provider filter" })).not.toBeInTheDocument();
  });

  it("combines name, provider, and status filters and resets an empty result", async () => {
    const user = userEvent.setup();
    mockFetch(200, [
      source({ repo: "acme/platform" }),
      source({ kind: "upload", repo: "decision.txt", display_name: "Architecture decision", status: "FAILED" }),
      source({ kind: "slack", repo: "TTEAM", display_name: "Engineering", status: "SUCCESS" }),
    ]);
    renderInventory("VIEWER");
    const inventory = await screen.findByRole("list", { name: "Indexed sources" });
    await user.type(screen.getByRole("searchbox", { name: "Search sources" }), "ARCHITECTURE");
    await user.click(screen.getByRole("combobox", { name: "Source provider: All providers" }));
    await user.click(screen.getByRole("option", { name: "Documents" }));
    await user.click(screen.getByRole("combobox", { name: "Source status: All statuses" }));
    await user.click(screen.getByRole("option", { name: "Needs attention" }));
    expect(within(inventory).getAllByRole("listitem")).toHaveLength(1);
    expect(within(inventory).getByText("Architecture decision")).toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 3 sources")).toBeInTheDocument();
    await user.click(screen.getByRole("combobox", { name: "Source status: Needs attention" }));
    await user.click(screen.getByRole("option", { name: "Connected" }));
    expect(screen.getByText("No sources match these filters.")).toBeInTheDocument();
    expect(screen.queryByText("No indexed sources yet")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(within(inventory).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByRole("searchbox", { name: "Search sources" })).toHaveValue("");
    expect(screen.getByRole("combobox", { name: "Source provider: All providers" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("combobox", { name: "Source status: All statuses" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: /remove architecture/i })).not.toBeInTheDocument();
  });

  it("puts failed sources before syncing and connected sources without changing totals", async () => {
    mockFetch(200, [
      source({ repo: "acme/connected", status: "SUCCESS", total_items: 1 }),
      source({ repo: "acme/syncing", status: "PENDING", total_items: 2 }),
      source({ repo: "acme/failed", status: "FAILED", total_items: 3 }),
    ]);
    renderInventory("VIEWER");
    const inventory = await screen.findByRole("list", { name: "Indexed sources" });
    const rows = within(inventory).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("acme/failed");
    expect(rows[1]).toHaveTextContent("acme/syncing");
    expect(rows[2]).toHaveTextContent("acme/connected");
    expect(screen.getByText("3 sources · 6 items indexed")).toBeInTheDocument();
  });
});


it("filters Jira sources independently from repositories", async () => {
  const user = userEvent.setup();
  mockFetch(200, [source({repo:"acme/platform"}), source({kind:"jira", repo:"jira/cloud/PROJ", display_name:"Project issues"})]);
  renderInventory("VIEWER");
  const inventory = await screen.findByRole("list", {name:"Indexed sources"});
  await user.click(screen.getByRole("combobox", {name:"Source provider: All providers"}));
  await user.click(screen.getByRole("option", {name:"Jira"}));
  expect(within(inventory).getAllByRole("listitem")).toHaveLength(1);
  expect(within(inventory).getByText("jira/cloud/PROJ")).toBeInTheDocument();
  expect(within(inventory).queryByText("acme/platform")).not.toBeInTheDocument();
});
