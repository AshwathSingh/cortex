import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SuggestedConnections } from "./suggested-connections";
import type { ConnectionSuggestion } from "@/lib/api-types";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const items: ConnectionSuggestion[] = [
  { id: "e1", relationship_type: "IMPLEMENTS", confidence: .69, created_at: null, evidence: "The PR describes the planned delivery behavior.", source: { key: "PullRequest:52", type: "PullRequest", title: "Delivery worker", url: null }, target: { key: "DocumentSection:upload/plan/1", type: "DocumentSection", title: "Delivery requirements", url: null } },
  { id: "e2", relationship_type: "DEPENDS_ON", confidence: .65, created_at: null, evidence: "Needs the cursor schema.", source: { key: "Issue:9", type: "Issue", title: "Recovery task", url: null }, target: { key: "PullRequest:10", type: "PullRequest", title: "Cursor schema", url: null } },
  { id: "e3", relationship_type: "RELATED_TO", confidence: .5, created_at: null, evidence: null, source: { key: "Issue:20", type: "Issue", title: "Retry limits", url: null }, target: { key: "Issue:21", type: "Issue", title: "Timeouts", url: null } },
];
const props = { workspaceId: "w1", canEdit: true, version: 0, onChanged: vi.fn(), onClose: vi.fn() };
function mockFetch(handler?: (url: string, init?: RequestInit) => Promise<Response> | undefined) {
  const mock = vi.fn((url: string, init?: RequestInit) => handler?.(String(url), init) ?? Promise.resolve(
    String(url).includes('/graph/nodes/') ? json({ content: `Original source text for ${String(url).split('/').at(-1)}` }) : json(items),
  ));
  vi.stubGlobal("fetch", mock);
  return mock;
}
beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { this.removeAttribute("open"); } });
});

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("suggestion review workflow", () => {
  it("shows actual source text separately from the agent rationale and preserves encoded IDs", async () => {
    const fetch = mockFetch();
    render(<SuggestedConnections {...props} />);
    const detail = await screen.findByLabelText("Selected relationship");
    expect(within(detail).getByText("Delivery worker")).toBeInTheDocument();
    expect(await within(detail).findByText(/Original source text for upload/)).toBeInTheDocument();
    expect(within(detail).getByRole("heading", { name: "Agent rationale" })).toBeInTheDocument();
    expect(within(detail).getByText(/An estimate, not verification/)).toBeInTheDocument();
    expect(fetch.mock.calls.some(([url]) => url.endsWith('/DocumentSection/upload%2Fplan%2F1'))).toBe(true);
    expect(within(detail).getAllByRole("link", { name: /Open artifact/ })[1]).toHaveAttribute("href", "/workspaces/w1/graph?node=DocumentSection%3Aupload%2Fplan%2F1");
  });

  it("filters the queue with search and the styled relationship menu", async () => {
    const user = userEvent.setup();
    mockFetch();render(<SuggestedConnections {...props} />);
    await screen.findByLabelText("Selected relationship");
    await user.click(screen.getByRole("button", { name: "Browse queue" }));
    await user.click(screen.getByRole("combobox", { name: "Relationship type: All types" }));
    await user.click(screen.getByRole("option", { name: "depends on" }));
    expect(screen.getByRole("navigation", { name: "Suggestions awaiting review" })).toHaveTextContent("Recovery task");
    await user.type(screen.getByRole("searchbox"), "unmatched");
    expect(screen.getByText("No suggestions match these filters.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await user.click(screen.getByRole("button", { name: "Back to review" }));
    expect(screen.getByLabelText("Selected relationship")).toBeInTheDocument();
  });

  it("uses keyboard navigation without interpreting search typing as review shortcuts", async () => {
    const user = userEvent.setup();mockFetch();render(<SuggestedConnections {...props} />);
    await screen.findByLabelText("Selected relationship");
    await user.click(screen.getByRole("button", { name: "Next suggestion" }));
    expect(within(screen.getByLabelText("Selected relationship")).getByText("Recovery task")).toBeInTheDocument();
    await user.keyboard("j");
    expect(within(screen.getByLabelText("Selected relationship")).getByText("Retry limits")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Browse queue" }));
    await user.type(screen.getByRole("searchbox"), "Retry");
    expect(screen.getByRole("searchbox")).toHaveValue("Retry");
    await user.keyboard("{Escape}");
    expect(screen.getByRole("searchbox")).toHaveValue("");
  });

  it("advances after approval, announces the result and prevents duplicate submissions", async () => {
    let finish: ((response: Response) => void) | undefined;
    const fetch = mockFetch((_url, init) => init?.method === "POST" ? new Promise((resolve) => { finish = resolve; }) : undefined);
    const onChanged=vi.fn();render(<SuggestedConnections {...props} onChanged={onChanged} />);
    const approve=await screen.findByRole("button", { name: "Approve" });
    fireEvent.click(approve);fireEvent.click(approve);
    expect(fetch.mock.calls.filter(([,init]) => init?.method === "POST")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    await act(async () => finish?.(json({ status: "active" })));
    expect(await screen.findByRole("status")).toHaveTextContent("Connection approved");
    expect(within(screen.getByLabelText("Selected relationship")).getByText("Recovery task")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("keeps a failed decision in the queue and allows retry", async () => {
    const user=userEvent.setup();mockFetch((_url, init) => init?.method === "POST" ? Promise.resolve(json({detail:'Unavailable'},503)) : undefined);
    render(<SuggestedConnections {...props} />);
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reject");
    expect(within(screen.getByLabelText("Selected relationship")).getByText("Delivery worker")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  });

  it("retains selection on refresh and ignores superseded responses", async () => {
    let finish: ((response:Response)=>void)|undefined;
    let loads=0;
    mockFetch((url) => {
      if(!url.endsWith('/suggestions'))return undefined;
      loads+=1;
      if(loads===2)return new Promise(resolve=>{finish=resolve;});
      return Promise.resolve(json(items));
    });
    const view=render(<SuggestedConnections {...props} />);
    await screen.findByLabelText("Selected relationship");
    fireEvent.click(screen.getByRole("button", { name: "Browse queue" }));
    const list=await screen.findByRole("navigation", { name: "Suggestions awaiting review" });
    fireEvent.click(within(list).getAllByRole("button")[1]);
    view.rerender(<SuggestedConnections {...props} version={1} />);
    view.rerender(<SuggestedConnections {...props} version={2} />);
    await waitFor(()=>expect(loads).toBe(3));
    await act(async()=>finish?.(json([])));
    expect(within(screen.getByLabelText("Selected relationship")).getByText("Recovery task")).toBeInTheDocument();
  });

  it("does not let a stale refresh resurrect a reviewed suggestion", async () => {
    let refresh: ((response:Response)=>void)|undefined;
    let loads=0;
    mockFetch((url,init)=>{
      if(init?.method==='POST')return Promise.resolve(json({status:'active'}));
      if(url.endsWith('/suggestions') && ++loads===2)return new Promise(resolve=>{refresh=resolve;});
      return undefined;
    });
    const view=render(<SuggestedConnections {...props} />);
    await screen.findByRole('button',{name:'Approve'});
    view.rerender(<SuggestedConnections {...props} version={1} />);
    fireEvent.click(screen.getByRole('button',{name:'Approve'}));
    await waitFor(()=>expect(screen.getByRole('status')).toHaveTextContent('Connection approved'));
    await act(async()=>refresh?.(json(items)));
    fireEvent.click(screen.getByRole('button',{name:'Browse queue'}));
    expect(within(screen.getByRole('navigation',{name:'Suggestions awaiting review'})).queryByText('Delivery worker')).not.toBeInTheDocument();
  });

  it("shows load failure and unavailable source text without claiming an empty queue", async () => {
    mockFetch(()=>Promise.resolve(json({detail:'Unavailable'},503)));
    render(<SuggestedConnections {...props} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to refresh');
    expect(screen.queryByText('No connections are waiting for review.')).not.toBeInTheDocument();
  });
  it("keeps an action error visible when an earlier background refresh succeeds", async () => {
    let refresh: ((response:Response)=>void)|undefined;
    let loads=0;
    mockFetch((url,init)=>{
      if(init?.method==='POST')return Promise.resolve(json({detail:'Denied'},403));
      if(url.endsWith('/suggestions') && ++loads===2)return new Promise(resolve=>{refresh=resolve;});
      return undefined;
    });
    const view=render(<SuggestedConnections {...props} />);
    await screen.findByRole('button',{name:'Approve'});
    view.rerender(<SuggestedConnections {...props} version={1} />);
    fireEvent.click(screen.getByRole('button',{name:'Approve'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('You do not have permission');
    await act(async()=>refresh?.(json(items)));
    expect(screen.getByRole('alert')).toHaveTextContent('You do not have permission');
  });

  it("labels failed source loads without displaying agent rationale as source text", async () => {
    mockFetch((url)=>url.includes('/graph/nodes/') ? Promise.resolve(json({detail:'Unavailable'},503)):undefined);
    render(<SuggestedConnections {...props} />);
    expect(await screen.findAllByText('Source text unavailable. Review the original before deciding.')).toHaveLength(2);
    expect(screen.getByRole('heading',{name:'Agent rationale'})).toBeInTheDocument();
  });

  it("can retry a failed source excerpt without refetching the queue", async () => {
    const user=userEvent.setup();
    let sourceLoads=0;
    const fetch=mockFetch((url)=>{
      if(url.endsWith('/graph/nodes/PullRequest/52') && ++sourceLoads===1)return Promise.resolve(json({detail:'Unavailable'},503));
      return undefined;
    });
    render(<SuggestedConnections {...props} />);
    await user.click(await screen.findByRole('button',{name:'Retry source text for source'}));
    expect(await screen.findByText('Original source text for 52')).toBeInTheDocument();
    expect(fetch.mock.calls.filter(([url])=>url.endsWith('/suggestions'))).toHaveLength(1);
  });

  it("does not steal selection or focus when the reviewer navigates during a pending decision", async () => {
    const user=userEvent.setup();
    let finish: ((response:Response)=>void)|undefined;
    mockFetch((_url,init)=>init?.method==='POST' ? new Promise(resolve=>{finish=resolve;}) : undefined);
    render(<SuggestedConnections {...props} />);
    await user.click(await screen.findByRole('button',{name:'Approve'}));
    await user.click(screen.getByRole('button',{name:'Browse queue'}));
    const row=within(screen.getByRole('navigation',{name:'Suggestions awaiting review'})).getAllByRole('button')[2];
    await user.click(row);
    await act(async()=>finish?.(json({status:'active'})));
    await new Promise(resolve=>setTimeout(resolve,30));
    expect(screen.getByRole('heading',{name:'Suggested connections'})).toHaveFocus();
    expect(within(screen.getByLabelText('Selected relationship')).getByText('Retry limits')).toBeInTheDocument();
  });

  it("opens a focused panel with the queue and rationale collapsed", async () => {
    mockFetch();render(<SuggestedConnections {...props} />);
    await screen.findByRole('complementary',{name:'Suggested connections'});
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await screen.findByLabelText('Selected relationship');
    expect(screen.queryByRole('navigation',{name:'Suggestions awaiting review'})).not.toBeInTheDocument();
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.getByRole('heading',{name:'Agent rationale'}).closest('details')).not.toHaveAttribute('open');
    expect(screen.getByRole('heading',{name:'Suggested connections'})).toHaveFocus();
  });

  it("reveals long source text only when requested", async () => {
    const user=userEvent.setup();
    mockFetch((url)=>url.includes('/graph/nodes/') ? Promise.resolve(json({content:'A short source passage. '.repeat(15)+'ENDING-MARKER'})) : undefined);
    render(<SuggestedConnections {...props} />);
    const source=await screen.findByLabelText('Source artifact');
    const full=await within(source).findByText(/ENDING-MARKER/);
    expect(full).not.toBeVisible();
    await user.click(within(source).getByText('Read more source text'));
    expect(full).toBeVisible();
  });

  it("closes review with Escape without taking a decision", async () => {
    const fetch=mockFetch();const onClose=vi.fn();
    render(<SuggestedConnections {...props} onClose={onClose} />);
    fireEvent.keyDown(await screen.findByRole('complementary',{name:'Suggested connections'}),{key:'Escape'});
    expect(onClose).toHaveBeenCalledOnce();
    expect(fetch.mock.calls.some(([,init])=>init?.method==='POST')).toBe(false);
  });

  it("reports the selected preview and clears it when review closes", async () => {
    const user=userEvent.setup();mockFetch();const onPreviewChange=vi.fn();
    const view=render(<SuggestedConnections {...props} onPreviewChange={onPreviewChange} />);
    await waitFor(()=>expect(onPreviewChange).toHaveBeenLastCalledWith(items[0]));
    await user.click(screen.getByRole('button',{name:'Next suggestion'}));
    await waitFor(()=>expect(onPreviewChange).toHaveBeenLastCalledWith(items[1]));
    view.unmount();
    expect(onPreviewChange).toHaveBeenLastCalledWith(null);
  });

});
