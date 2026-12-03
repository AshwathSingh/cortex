import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SuggestRelationships } from "./suggest-relationships";
import type { ConnectionSummary } from "@/lib/api-types";

const summary: ConnectionSummary={enabled:true,pending_review:0,analysis:{unanalysed:10},detection_status:'idle',run_id:null};
const plan={revision:'a'.repeat(64),artifacts:10,candidate_pairs:150,comparisons:100,max_requests:400,auto_add_above:.8,review_floor:.4,run_limit:100};
const json=(body:unknown,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});
beforeEach(()=>{
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  Object.defineProperty(HTMLDialogElement.prototype,'close',{configurable:true,value(){this.removeAttribute('open');}});
});
afterEach(()=>{vi.unstubAllGlobals();vi.clearAllMocks();});

it('estimates on open without starting analysis; cancel restores focus',async()=>{
  const user=userEvent.setup();const fetch=vi.fn(()=>Promise.resolve(json(plan)));vi.stubGlobal('fetch',fetch);
  render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={vi.fn()} />);
  expect(fetch).not.toHaveBeenCalled();
  const trigger=screen.getByRole('button',{name:'Suggest relationships'});
  await user.click(trigger);
  expect(await screen.findByText(/100 comparisons/)).toBeInTheDocument();
  expect(screen.getByText(/Scores above 80%/)).toHaveTextContent('through 80% go to review');
  await user.click(screen.getByRole('button',{name:'Cancel'}));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();expect(fetch).toHaveBeenCalledTimes(1);
});

it('confirms the revision and stays busy until the queued run is observed',async()=>{
  const user=userEvent.setup();const changed=vi.fn();
  const fetch=vi.fn((input:RequestInfo|URL)=>Promise.resolve(String(input).endsWith('/plan')?json(plan):json({status:'queued',run_id:'r1'})));
  vi.stubGlobal('fetch',fetch);
  const view=render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={changed} />);
  await user.click(screen.getByRole('button',{name:'Suggest relationships'}));await screen.findByText(/100 comparisons/);
  await user.click(screen.getByRole('button',{name:'Start detection'}));
  await waitFor(()=>expect(changed).toHaveBeenCalledTimes(1));
  expect(fetch).toHaveBeenCalledWith('/api/workspaces/w/connections/detect',expect.objectContaining({method:'POST',body:JSON.stringify({revision:plan.revision})}));
  expect(screen.getByRole('button',{name:'Detecting relationships…'})).toBeDisabled();
  view.rerender(<SuggestRelationships workspaceId="w" summary={{...summary,run_id:'r1',detection_status:'complete',pending_review:3,last_run:{created:2,pending:3,updated:0,considered:5,failed:0,limited:false}}} onChanged={changed} />);
  expect(screen.getByRole('button',{name:'Suggest relationships'})).toBeEnabled();
  expect(screen.getByRole('status')).toHaveTextContent('2 added · 3 awaiting review');
});

it('refreshes a stale estimate without automatically restarting',async()=>{
  const user=userEvent.setup();let reads=0;
  const fetch=vi.fn((input:RequestInfo|URL)=>Promise.resolve(String(input).endsWith('/plan')?json({...plan,revision:String(++reads).repeat(64)}):json({detail:'Sources changed. Review a fresh estimate.'},409)));
  vi.stubGlobal('fetch',fetch);
  render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={vi.fn()} />);
  await user.click(screen.getByRole('button',{name:'Suggest relationships'}));await screen.findByText(/100 comparisons/);
  await user.click(screen.getByRole('button',{name:'Start detection'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Review a fresh estimate');
  expect(screen.getByRole('button',{name:'Start detection'})).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Refresh estimate'}));
  await waitFor(()=>expect(reads).toBe(2));
  expect(fetch.mock.calls.filter(([url])=>String(url).endsWith('/detect'))).toHaveLength(1);
});

it('blocks duplicate starts and cancel while the start request is in flight',async()=>{
  const user=userEvent.setup();let finish!:(value:Response)=>void;
  const fetch=vi.fn((input:RequestInfo|URL)=>String(input).endsWith('/plan')?Promise.resolve(json(plan)):new Promise<Response>((resolve)=>{finish=resolve;}));
  vi.stubGlobal('fetch',fetch);
  render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={vi.fn()} />);
  await user.click(screen.getByRole('button',{name:'Suggest relationships'}));await screen.findByText(/100 comparisons/);
  const start=screen.getByRole('button',{name:'Start detection'});fireEvent.click(start);fireEvent.click(start);
  expect(screen.getByRole('button',{name:'Cancel'})).toBeDisabled();
  fireEvent(screen.getByRole('dialog'),new Event('cancel',{bubbles:true,cancelable:true}));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(fetch.mock.calls.filter(([url])=>String(url).endsWith('/detect'))).toHaveLength(1);
  finish(json({status:'queued',run_id:'r1'}));
  await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

it('cannot start when disabled or there are no candidates',async()=>{
  const user=userEvent.setup();const fetch=vi.fn(()=>Promise.resolve(json({...plan,comparisons:0,candidate_pairs:0,max_requests:0})));vi.stubGlobal('fetch',fetch);
  const view=render(<SuggestRelationships workspaceId="w" summary={{...summary,enabled:false}} onChanged={vi.fn()} />);
  expect(screen.getByRole('button',{name:'Suggest relationships'})).toBeDisabled();expect(fetch).not.toHaveBeenCalled();
  view.rerender(<SuggestRelationships workspaceId="w" summary={summary} onChanged={vi.fn()} />);
  await user.click(screen.getByRole('button',{name:'Suggest relationships'}));
  expect(await screen.findByText(/No new candidate relationships/)).toBeInTheDocument();
  expect(screen.getByRole('button',{name:'Start detection'})).toBeDisabled();
});


it.each([
  { ...summary, detection_status: 'idle', run_id: null },
  { ...summary, detection_status: 'complete', run_id: 'r2' },
] satisfies ConnectionSummary[])('recovers when the server reports $detection_status after the acknowledged run', async (latest) => {
  const user = userEvent.setup();
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => Promise.resolve(String(input).endsWith('/plan') ? json(plan) : json({status:'queued',run_id:'r1'}))));
  const changed = vi.fn();
  const view = render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={changed} />);
  await user.click(screen.getByRole('button', {name:'Suggest relationships'}));
  await screen.findByText(/100 comparisons/);
  await user.click(screen.getByRole('button', {name:'Start detection'}));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  view.rerender(<SuggestRelationships workspaceId="w" summary={latest} onChanged={changed} />);
  expect(screen.getByRole('button', {name:'Suggest relationships'})).toBeEnabled();
  view.rerender(<SuggestRelationships workspaceId="w" summary={{...latest, detection_status:'running',run_id:'r3'}} onChanged={changed} />);
  expect(screen.getByRole('button', {name:'Detecting relationships…'})).toBeDisabled();
});


it('expires the local acknowledgement when status refresh fails', async () => {
  vi.useFakeTimers();
  try {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => Promise.resolve(String(input).endsWith('/plan') ? json(plan) : json({status:'queued',run_id:'r1'}))));
    render(<SuggestRelationships workspaceId="w" summary={summary} onChanged={vi.fn()} />);
    await act(async () => { fireEvent.click(screen.getByRole('button', {name:'Suggest relationships'})); });
    await act(async () => { fireEvent.click(screen.getByRole('button', {name:'Start detection'})); });
    expect(screen.getByRole('button', {name:'Detecting relationships…'})).toBeDisabled();
    act(() => vi.advanceTimersByTime(15_000));
    expect(screen.getByRole('button', {name:'Suggest relationships'})).toBeEnabled();
  } finally {
    vi.useRealTimers();
  }
});
