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
  put?: () => Response;
  del?: () => Response;
}) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (String(url).endsWith("/sources/options"))
      return json({
        can_manage_sources: true,
        providers: [{ kind: "jira", available: true, reason: null }],
      });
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
  expect(await screen.findByText(/rejected the email or API token/)).toBeVisible();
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
  expect(screen.getByRole("alertdialog")).toHaveTextContent(/stay in the graph/);
  await user.click(screen.getByRole("button", { name: "Disconnect and keep data" }));
  await waitFor(() =>
    expect(screen.getByText(/Jira is disconnected/)).toBeVisible(),
  );
  expect(fetchMock).toHaveBeenCalledWith(
    `/api/workspaces/${WS}/jira`,
    expect.objectContaining({ method: "DELETE" }),
  );
});
