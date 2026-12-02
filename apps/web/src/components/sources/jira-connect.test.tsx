import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { JiraConnect } from "@/components/sources/jira-connect";
import type { JiraConnection } from "@/lib/api-types";

const WS = "ccccccc0-0000-4000-8000-00000000c0de";
const { router } = vi.hoisted(() => ({
  router: { replace: vi.fn(), push: vi.fn(), refresh: vi.fn() },
}));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const CONNECTED: JiraConnection = {
  site_url: "https://acme.atlassian.net",
  email: "me@acme.com",
  api_token: "••••",
  status: "connected",
  selected_project_keys: [],
  last_synced_at: null,
  workspace_id: WS,
};

function mockApi(handlers: {
  jira: () => Response;
  route?: (url: string, init?: RequestInit) => Response | undefined;
  put?: () => Response;
  del?: () => Response;
}) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (String(url).endsWith("/sources/options"))
      return json({
        can_manage_sources: true,
        providers: [{ kind: "jira", available: true, reason: null }],
      });
    const routed = handlers.route?.(String(url), init);
    if (routed) return routed;
    if (init?.method === "PUT") return handlers.put!();
    if (init?.method === "DELETE") return handlers.del!();
    return handlers.jira();
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

it("shows a clear error for rejected credentials and keeps the form", async () => {
  mockApi({
    jira: () => json(null),
    put: () => json({ detail: "Jira rejected the email or API token." }, 400),
  });
  render(<JiraConnect workspaceId={WS} />);
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Site URL"), "acme");
  await user.type(screen.getByLabelText("Atlassian email"), "me@acme.com");
  await user.type(screen.getByLabelText("API token"), "bad");
  await user.click(screen.getByRole("button", { name: "Connect Jira" }));
  expect(
    await screen.findByText(/rejected the email or API token/),
  ).toBeVisible();
  expect(screen.getByLabelText("API token")).toBeVisible();
});

it("shows only a masked token once connected, and disconnect keeps data", async () => {
  const fetchMock = mockApi({
    jira: () => json(CONNECTED),
    del: () => new Response(null, { status: 204 }),
  });
  render(<JiraConnect workspaceId={WS} />);
  expect(await screen.findByText("••••")).toBeVisible();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    /stay in the graph/,
  );
  await user.click(
    screen.getByRole("button", { name: "Disconnect and keep data" }),
  );
  await waitFor(() =>
    expect(screen.getByText(/Jira is disconnected/)).toBeVisible(),
  );
  expect(fetchMock).toHaveBeenCalledWith(
    `/api/workspaces/${WS}/jira`,
    expect.objectContaining({ method: "DELETE" }),
  );
});

it("lets an editor pick projects and import their issues", async () => {
  let saved: unknown;
  const fetchMock = mockApi({
    jira: () => json(CONNECTED),
    route: (url, init) => {
      if (url.endsWith("/jira/projects") && !init?.method)
        return json([{ key: "KAN", name: "Kanban" }]);
      if (url.endsWith("/jira/projects") && init?.method === "PUT") {
        saved = JSON.parse(String(init.body));
        return json({ ...CONNECTED, selected_project_keys: ["KAN"] });
      }
      if (url === "/api/ingest/jira")
        return json({ site: CONNECTED.site_url, issues: 5 });
    },
  });
  const onIngested = vi.fn();
  render(<JiraConnect workspaceId={WS} onIngested={onIngested} />);
  const user = userEvent.setup();
  expect(
    await screen.findByRole("button", { name: "Import issues" }),
  ).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Choose projects" }));
  await user.click(
    await screen.findByRole("checkbox", { name: "Kanban (KAN)" }),
  );
  await user.click(screen.getByRole("button", { name: "Save projects" }));
  expect(saved).toEqual({ project_keys: ["KAN"] });
  await user.click(
    await screen.findByRole("button", { name: "Import issues" }),
  );
  expect(await screen.findByText(/Synced 5 issues/)).toBeVisible();
  expect(onIngested).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/ingest/jira",
    expect.objectContaining({ method: "POST" }),
  );
});

it("shows the server's reason when the import fails", async () => {
  mockApi({
    jira: () => json({ ...CONNECTED, selected_project_keys: ["KAN"] }),
    route: (url) =>
      url === "/api/ingest/jira"
        ? json(
            { detail: "Jira rejected the stored credentials. Reconnect Jira." },
            502,
          )
        : undefined,
  });
  render(<JiraConnect workspaceId={WS} />);
  await userEvent
    .setup()
    .click(await screen.findByRole("button", { name: "Import issues" }));
  expect(await screen.findByText(/Reconnect Jira/)).toBeVisible();
});

it("shows the last sync time and offers Sync now once synced", async () => {
  mockApi({
    jira: () =>
      json({
        ...CONNECTED,
        selected_project_keys: ["KAN"],
        last_synced_at: "2026-12-01T20:00:00Z",
      }),
  });
  render(<JiraConnect workspaceId={WS} />);
  expect(await screen.findByRole("button", { name: "Sync now" })).toBeEnabled();
  expect(screen.queryByText("Never")).not.toBeInTheDocument();
  expect(screen.getByText("Last synced")).toBeVisible();
});
