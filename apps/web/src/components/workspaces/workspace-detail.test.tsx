import { useState } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssistantConversationProvider } from "@/components/workspaces/assistant-conversation-context";
import { WorkspaceDetail } from "@/components/workspaces/workspace-detail";
import {
  WorkspaceProvider,
  type WorkspaceContextValue,
} from "@/components/workspaces/workspace-context";
import type { AuthenticatedUser, WorkspaceSummary } from "@/lib/api-types";

const WORKSPACE = {
  id: "workspace-1",
  name: "Cortex Engineering",
  description: null,
  role: "OWNER",
  permissions: [
    "sources.write",
    "members.manage",
    "roles.manage",
    "workspace.delete",
  ],
  created_at: "2026-09-28T00:00:00Z",
} satisfies WorkspaceSummary;

const SECOND_WORKSPACE = {
  ...WORKSPACE,
  id: "workspace-2",
  name: "Platform Engineering",
} satisfies WorkspaceSummary;

const USER = {
  id: "user-1",
  email: "ash@example.com",
  display_name: "Ash Ketchum",
} satisfies AuthenticatedUser;

const ASSISTANT_RESPONSE = {
  answer:
    "This placeholder demonstrates how Cortex will present an evidence-backed answer.",
  citations: [
    {
      id: "workspace-graph",
      kind: "graph",
      label: "Graph explorer",
      description: "Inspect entities and relationships",
    },
    {
      id: "workspace-sources",
      kind: "sources",
      label: "Project sources",
      description: "Review the indexed source material",
    },
  ],
};

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function renderWorkspaceDetail(
  overrides: Partial<WorkspaceContextValue> = {},
) {
  return render(
    <WorkspaceProvider
      value={{
        workspaceId: WORKSPACE.id,
        workspace: WORKSPACE,
        user: USER,
        isLoading: false,
        error: null,
        ...overrides,
      }}
    >
      <AssistantConversationProvider workspaceId={WORKSPACE.id}>
        <WorkspaceDetail workspaceId={WORKSPACE.id} />
      </AssistantConversationProvider>
    </WorkspaceProvider>,
  );
}

beforeEach(() => {
  window.sessionStorage.clear();
  vi.stubGlobal(
    "fetch",
    vi.fn(() => jsonResponse(200, ASSISTANT_RESPONSE)),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("WorkspaceDetail", () => {
  it("renders the shared workspace in the Cortex composer", () => {
    renderWorkspaceDetail();

    expect(
      screen.getByRole("heading", { level: 1, name: new RegExp(WORKSPACE.name) }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Graph-Aware Assistant")).not.toBeInTheDocument();
    expect(screen.getByText(`Workspace · ${WORKSPACE.name}`)).toBeInTheDocument();
    expect(screen.getByText(/trace project decisions/i)).toBeInTheDocument();
    const context = screen.getByRole("navigation", {
      name: "Available answer context",
    });
    expect(within(context).getByRole("link", { name: "Graph" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE.id}/graph`,
    );
    expect(within(context).getByRole("link", { name: "Sources" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE.id}/sources`,
    );
    expect(screen.getByLabelText(/ask cortex about this workspace/i)).toBeEnabled();
    expect(screen.getByRole("button", { name: /send question/i })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });

  it("uses a different heading when the home view is remounted", async () => {
    vi.spyOn(Math, "random").mockReturnValue(0);

    const firstPage = renderWorkspaceDetail();
    expect(
      screen.getByRole("heading", {
        level: 1,
        name: /What should we explore in/,
      }),
    ).toBeInTheDocument();
    await vi.waitFor(() =>
      expect(
        window.sessionStorage.getItem(`cortex:home-heading:${WORKSPACE.id}`),
      ).toBe("0"),
    );
    firstPage.unmount();

    renderWorkspaceDetail();
    await vi.waitFor(() =>
      expect(
        screen.getByRole("heading", {
          level: 1,
          name: /What would you like to understand about/,
        }),
      ).toBeInTheDocument(),
    );
  });

  it("places a suggested question into the composer", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();

    await user.click(
      screen.getByRole("button", { name: "Show open contradictions" }),
    );

    expect(screen.getByLabelText(/ask cortex about this workspace/i)).toHaveValue(
      "Show open contradictions",
    );
    expect(screen.getByRole("button", { name: /send question/i })).toHaveAttribute(
      "aria-disabled",
      "false",
    );
  });

  it("adds the user question and a placeholder assistant response", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();

    await user.type(
      screen.getByLabelText(/ask cortex about this workspace/i),
      "Why Neo4j?",
    );
    await user.click(screen.getByRole("button", { name: /send question/i }));

    expect(screen.getByLabelText("Conversation history")).toBeInTheDocument();
    const turn = screen.getByRole("article", { name: "Conversation turn 1" });
    const userMessage = within(turn).getByRole("region", { name: "Your message" });
    expect(userMessage).toHaveTextContent(USER.display_name);
    expect(userMessage).toHaveTextContent("Why Neo4j?");
    expect(
      await within(turn).findByText(/evidence-backed answer/i),
    ).toBeInTheDocument();
    await user.click(within(turn).getByRole("button", { name: "Inspect Graph explorer" }));
    expect(within(screen.getByRole("complementary", { name: "Evidence" })).getByRole("link", { name: "Browse graph" })).toHaveAttribute("href", `/workspaces/${WORKSPACE.id}/graph`);
    await user.click(screen.getByRole("button", { name: "Close evidence" }));
    await user.click(within(turn).getByRole("button", { name: "Inspect Project sources" }));
    expect(screen.getByRole("link", { name: "Browse sources" })).toHaveAttribute("href", `/workspaces/${WORKSPACE.id}/sources`);
    await user.click(screen.getByRole("button", { name: "Close evidence" }));
    await user.click(screen.getByRole("button", { name: "Ask a follow-up" }));
    expect(screen.getByLabelText(/ask cortex about this workspace/i)).toHaveValue(
      "",
    );
    expect(screen.getByLabelText(/ask cortex about this workspace/i)).toHaveFocus();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Why Neo4j?",
    );
  });

  it("starts a new conversation from the session header", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "Why Neo4j?");
    await user.click(screen.getByRole("button", { name: /send question/i }));
    await screen.findByText(/evidence-backed answer/i);
    await user.click(
      screen.getByRole("button", { name: "New conversation" }),
    );

    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 1, name: new RegExp(WORKSPACE.name) }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "New conversation" }),
    ).not.toBeInTheDocument();
    expect(input).toHaveFocus();
  });

  it("starts with a blank conversation when the workspace changes", async () => {
    const user = userEvent.setup();
    const page = renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "Why Neo4j?");
    await user.click(screen.getByRole("button", { name: /send question/i }));

    page.rerender(
      <WorkspaceProvider
        value={{
          workspaceId: SECOND_WORKSPACE.id,
          workspace: SECOND_WORKSPACE,
          user: USER,
          isLoading: false,
          error: null,
        }}
      >
        <AssistantConversationProvider workspaceId={SECOND_WORKSPACE.id}>
          <WorkspaceDetail workspaceId={SECOND_WORKSPACE.id} />
        </AssistantConversationProvider>
      </WorkspaceProvider>,
    );

    await vi.waitFor(() =>
      expect(screen.queryByRole("article")).not.toBeInTheDocument(),
    );
    expect(
      screen.getByRole("heading", {
        level: 1,
        name: new RegExp(SECOND_WORKSPACE.name),
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(`Workspace · ${SECOND_WORKSPACE.name}`)).toBeInTheDocument();
    expect(input).toHaveValue("");
    expect(input).toHaveFocus();
  });

  it("turns suggested follow-ups into editable questions", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "Why Neo4j?");
    await user.click(screen.getByRole("button", { name: /send question/i }));
    await screen.findByText(/evidence-backed answer/i);
    await user.click(
      screen.getByRole("button", { name: "Trace the related decisions" }),
    );

    expect(input).toHaveValue("Trace the related decisions");
    expect(input).toHaveFocus();
  });

  it("keeps earlier messages when a follow-up question is submitted", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "Why Neo4j?");
    await user.click(screen.getByRole("button", { name: /send question/i }));
    await screen.findByText(/evidence-backed answer/i);
    await user.type(input, "What data is stored there?");
    await user.click(screen.getByRole("button", { name: /send question/i }));

    const turns = screen.getAllByRole("article");
    expect(turns).toHaveLength(2);
    expect(turns[0]).toHaveTextContent("Why Neo4j?");
    expect(turns[1]).toHaveTextContent("What data is stored there?");
  });

  it("submits with Enter while keeping Shift+Enter available for a new line", async () => {
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "First line{Shift>}{Enter}{/Shift}Second line");
    expect(input).toHaveValue("First line\nSecond line");

    await user.type(input, "{Enter}");

    expect(screen.getByRole("article", { name: "Conversation turn 1" })).toHaveTextContent(
      "First line Second line",
    );
  });

  it("shows a pending state and prevents duplicate submissions", async () => {
    let resolveRequest: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          resolveRequest = resolve;
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);

    await user.type(input, "Why Neo4j?");
    await user.click(screen.getByRole("button", { name: /send question/i }));

    expect(screen.getByRole("status")).toHaveTextContent(/finding relevant workspace evidence/i);
    expect(input).toBeEnabled();
    expect(screen.getByRole("button", { name: "Stop waiting" })).toBeEnabled();
    expect(fetchMock).toHaveBeenCalledOnce();

    resolveRequest?.(
      new Response(JSON.stringify(ASSISTANT_RESPONSE), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    expect(await screen.findByText(/evidence-backed answer/i)).toBeInTheDocument();
    expect(input).toBeEnabled();
  });

  it("cancels an in-flight response when a new conversation starts", async () => {
    let requestSignal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        requestSignal = init?.signal ?? undefined;
        return new Promise<Response>((_resolve, reject) => {
          requestSignal?.addEventListener("abort", () => {
            reject(new DOMException("The request was aborted.", "AbortError"));
          });
        });
      }),
    );
    const user = userEvent.setup();
    renderWorkspaceDetail();

    await user.type(
      screen.getByLabelText(/ask cortex about this workspace/i),
      "Why Neo4j?",
    );
    await user.click(screen.getByRole("button", { name: /send question/i }));
    await user.click(screen.getByRole("button", { name: "New conversation" }));

    expect(requestSignal?.aborted).toBe(true);
    await vi.waitFor(() =>
      expect(screen.queryByRole("article")).not.toBeInTheDocument(),
    );
    expect(screen.getByLabelText(/ask cortex about this workspace/i)).toBeEnabled();
  });

  it("shows backend errors and retries the same turn", async () => {
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() =>
        jsonResponse(503, { detail: "The assistant is temporarily unavailable." }),
      )
      .mockImplementationOnce(() => jsonResponse(200, ASSISTANT_RESPONSE));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderWorkspaceDetail();

    await user.type(
      screen.getByLabelText(/ask cortex about this workspace/i),
      "Why Neo4j?",
    );
    await user.click(screen.getByRole("button", { name: /send question/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /temporarily unavailable/i,
    );
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/evidence-backed answer/i)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getAllByRole("article")).toHaveLength(1);
  });
});


describe("daily chat controls", () => {
  it("keeps the next draft editable while a response is pending", async () => {
    let finish: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);
    await user.type(input, "First question{Enter}");
    await user.type(input, "Next draft{Enter}");
    expect(input).toHaveValue("Next draft");
    expect(fetchMock).toHaveBeenCalledOnce();
    await act(async () => finish?.(new Response(JSON.stringify(ASSISTANT_RESPONSE), { status: 200, headers: { "Content-Type": "application/json" } })));
    expect(input).toHaveValue("Next draft");
    expect(screen.getByRole("button", { name: "Send question" })).toBeEnabled();
  });

  it("stops waiting immediately and rejects a late answer without losing the draft", async () => {
    let finishOld: ((response: Response) => void) | undefined;
    let signal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn()
      .mockImplementationOnce((_url, init: RequestInit) => {
        signal = init.signal ?? undefined;
        return new Promise<Response>((resolve) => { finishOld = resolve; });
      })
      .mockImplementationOnce(() => jsonResponse(200, ASSISTANT_RESPONSE)));
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);
    await user.type(input, "First question{Enter}");
    await user.type(input, "Next question");
    await user.click(screen.getByRole("button", { name: "Stop waiting" }));
    expect(signal?.aborted).toBe(true);
    expect(screen.getByText("Stopped waiting for this response.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(input).toHaveValue("Next question");
    await user.click(screen.getByRole("button", { name: "Send question" }));
    await screen.findByText(/evidence-backed answer/i);
    await act(async () => finishOld?.(new Response(JSON.stringify(ASSISTANT_RESPONSE), { status: 200, headers: { "Content-Type": "application/json" } })));
    const oldTurn = screen.getByRole("article", { name: "Conversation turn 1" });
    expect(oldTurn).toHaveTextContent("Stopped waiting");
    expect(oldTurn).not.toHaveTextContent("evidence-backed answer");
    expect(screen.getAllByRole("article")).toHaveLength(2);
  });

  it("opens a cited artifact directly and labels evidence without a preview badge", async () => {
    vi.stubGlobal("fetch", vi.fn(() => jsonResponse(200, {
      answer: "Source excerpts from indexed records: Use PKCE for browser login.",
      citations: [{ id: "E1", kind: "graph", label: "OAuth decision", description: "Use PKCE for browser login.", node_key: "Document:folder/a:b" }],
    })));
    const user = userEvent.setup();
    renderWorkspaceDetail();
    await user.type(screen.getByLabelText(/ask cortex about this workspace/i), "Why PKCE?{Enter}");
    await user.click(await screen.findByRole("button", { name: "Inspect OAuth decision" }));
    expect(screen.getByRole("link", { name: "Open artifact in graph" })).toHaveAttribute("href", `/workspaces/${WORKSPACE.id}/graph?node=Document%3Afolder%2Fa%3Ab`);
    expect(screen.queryByText("Preview")).not.toBeInTheDocument();
    expect(screen.getByText("Supporting evidence")).toBeInTheDocument();
  });
});


it("preserves an unsent draft when leaving chat to inspect evidence", async () => {
  function Views() {
    const [chatOpen, setChatOpen] = useState(true);
    return <>
      <button type="button" onClick={() => setChatOpen((open) => !open)}>Switch view</button>
      {chatOpen ? <WorkspaceDetail workspaceId={WORKSPACE.id} /> : <p>Evidence view</p>}
    </>;
  }
  const user = userEvent.setup();
  render(
    <WorkspaceProvider value={{ workspaceId: WORKSPACE.id, workspace: WORKSPACE, user: USER, isLoading: false, error: null }}>
      <AssistantConversationProvider workspaceId={WORKSPACE.id}><Views /></AssistantConversationProvider>
    </WorkspaceProvider>,
  );
  await user.type(screen.getByLabelText(/ask cortex about this workspace/i), "Keep this question");
  await user.click(screen.getByRole("button", { name: "Switch view" }));
  expect(screen.getByText("Evidence view")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Switch view" }));
  expect(screen.getByLabelText(/ask cortex about this workspace/i)).toHaveValue("Keep this question");
});

it("does not pull a reader to the bottom when an answer arrives", async () => {
  let finish: ((response: Response) => void) | undefined;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; })));
  const user = userEvent.setup();
  renderWorkspaceDetail();
  await user.type(screen.getByLabelText(/ask cortex about this workspace/i), "Question{Enter}");
  const history = screen.getByLabelText("Conversation history");
  Object.defineProperties(history, { scrollHeight: { value: 1200, configurable: true }, clientHeight: { value: 300, configurable: true } });
  history.scrollTop = 200;
  await act(async () => finish?.(new Response(JSON.stringify(ASSISTANT_RESPONSE), { status: 200, headers: { "Content-Type": "application/json" } })));
  expect(history.scrollTop).toBe(200);
});


it("inspects evidence in context and restores focus without losing a draft", async () => {
  const user = userEvent.setup();
  renderWorkspaceDetail();
  const input = screen.getByLabelText(/ask cortex about this workspace/i);
  await user.type(input, "Why Neo4j?{Enter}");
  const source = await screen.findByRole("button", { name: "Inspect Graph explorer" });
  await user.type(input, "Keep my follow-up");
  await user.click(source);
  const panel = screen.getByRole("complementary", { name: "Evidence" });
  expect(within(panel).getByText("Inspect entities and relationships")).toBeInTheDocument();
  expect(input).toHaveValue("Keep my follow-up");
  await vi.waitFor(() => expect(screen.getByRole("heading", { name: "Evidence" })).toHaveFocus());
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("complementary", { name: "Evidence" })).not.toBeInTheDocument();
  await vi.waitFor(() => expect(source).toHaveFocus());
  expect(source).toHaveAttribute("aria-expanded", "false");
  expect(input).toHaveValue("Keep my follow-up");
});

it("keeps focus in evidence when a later response finishes", async () => {
  let finish: ((response: Response) => void) | undefined;
  vi.stubGlobal("fetch", vi.fn()
    .mockImplementationOnce(() => jsonResponse(200, ASSISTANT_RESPONSE))
    .mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; })));
  const user = userEvent.setup();
  renderWorkspaceDetail();
  const input = screen.getByLabelText(/ask cortex about this workspace/i);
  await user.type(input, "First question{Enter}");
  const source = await screen.findByRole("button", { name: "Inspect Graph explorer" });
  await user.type(input, "Second question{Enter}");
  await user.click(source);
  const heading = screen.getByRole("heading", { name: "Evidence" });
  await vi.waitFor(() => expect(heading).toHaveFocus());
  await act(async () => finish?.(new Response(JSON.stringify(ASSISTANT_RESPONSE), { status: 200, headers: { "Content-Type": "application/json" } })));
  await new Promise((resolve) => setTimeout(resolve, 10));
  expect(heading).toHaveFocus();
});

it("jumps to a question and lets the reader return to the latest response", async () => {
  const user = userEvent.setup();
  renderWorkspaceDetail();
  await user.type(screen.getByLabelText(/ask cortex about this workspace/i), "First question{Enter}");
  await screen.findByText(/evidence-backed answer/i);
  const turn = screen.getByRole("article", { name: "Conversation turn 1" });
  const scroll = vi.fn();
  Object.defineProperty(turn, "scrollIntoView", { configurable: true, value: scroll });
  await user.click(screen.getByRole("button", { name: "Jump to question (1)" }));
  await user.click(within(screen.getByRole("dialog", { name: "Questions in this conversation" })).getByRole("button", { name: "First question" }));
  expect(scroll).toHaveBeenCalledWith({ block: "start", behavior: "smooth" });
  expect(turn).toHaveFocus();
  const history = screen.getByLabelText("Conversation history");
  Object.defineProperties(history, { scrollHeight: { value: 1000, configurable: true }, clientHeight: { value: 300, configurable: true } });
  history.scrollTop = 100;
  fireEvent.scroll(history);
  await user.click(screen.getByRole("button", { name: "Jump to latest ↓" }));
  expect(history.scrollTop).toBe(1000);
  expect(screen.queryByRole("button", { name: "Jump to latest ↓" })).not.toBeInTheDocument();
});


it("closes evidence when starting a new conversation and restores the welcome", async () => {
  const user = userEvent.setup();
  renderWorkspaceDetail();
  await user.type(screen.getByLabelText(/ask cortex about this workspace/i), "First question{Enter}");
  await user.click(await screen.findByRole("button", { name: "Inspect Graph explorer" }));
  expect(screen.getByRole("complementary", { name: "Evidence" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "New conversation" }));
  expect(screen.queryByRole("complementary", { name: "Evidence" })).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: new RegExp(WORKSPACE.name) })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Jump to question/ })).not.toBeInTheDocument();
});


it.each(['failed follow-up', 'cancelled follow-up', 'failed first question'] as const)(
  'retries a %s without using later conversation turns', async (scenario) => {
    const firstQuestionFailed = scenario === 'failed first question';
    const bodies: { question: string; history: { role: string; content: string }[] }[] = [];
    const failedRequest = firstQuestionFailed ? 1 : 2;
    vi.stubGlobal('fetch', vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(JSON.parse(String(init?.body)));
      if (bodies.length === failedRequest) {
        if (scenario === 'cancelled follow-up') {
          return new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
          });
        }
        return jsonResponse(503, { detail: 'Temporarily unavailable' });
      }
      return jsonResponse(200, ASSISTANT_RESPONSE);
    }));
    const user = userEvent.setup();
    renderWorkspaceDetail();
    const input = screen.getByLabelText(/ask cortex about this workspace/i);
    async function send(question: string) {
      await user.type(input, question);
      await user.click(screen.getByRole('button', { name: /send question/i }));
    }
    await send('Explain Horizon');
    if (!firstQuestionFailed) {
      await screen.findByText(/evidence-backed answer/i);
      await send('How exactly does it operate?');
    }
    if (scenario === 'cancelled follow-up') {
      await user.click(screen.getByRole('button', { name: /stop waiting/i }));
      expect(await screen.findByText('Stopped waiting for this response.')).toBeInTheDocument();
    } else {
      expect(await screen.findByRole('alert')).toHaveTextContent('Temporarily unavailable');
    }
    await send('Explain Nebula');
    await vi.waitFor(() => expect(input).toBeEnabled());
    const beforeRetry = bodies.length;
    await user.click(screen.getByRole('button', { name: scenario === 'cancelled follow-up' ? 'Retry question' : 'Try again' }));
    await vi.waitFor(() => expect(bodies).toHaveLength(beforeRetry + 1));
    const retried = bodies.at(-1)!;
    expect(retried.question).toBe(firstQuestionFailed ? 'Explain Horizon' : 'How exactly does it operate?');
    expect(retried.history).toEqual(firstQuestionFailed ? [] : [
      { role: 'user', content: 'Explain Horizon' },
      { role: 'assistant', content: ASSISTANT_RESPONSE.answer },
    ]);
  },
);
