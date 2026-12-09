import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ContradictionCheck } from "@/components/review/contradiction-check";

/** US-30: an editor sees the estimate, agrees to it, and the check runs. */

const WORKSPACE_ID = "ccccccc0-0000-4000-8000-00000000c0de";
const BASE = `/api/workspaces/${WORKSPACE_ID}/flags/contradictions`;

const PLAN = {
  revision: "a".repeat(64),
  artifacts: 12,
  candidate_pairs: 4,
  already_checked: 2,
  comparisons: 4,
  max_requests: 16,
  threshold: 0.7,
  subject_floor: 0.6,
  run_limit: 100,
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function serve(statuses: unknown[], plan: unknown = PLAN) {
  let reads = 0;
  const posts: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === `${BASE}/plan`) return Promise.resolve(json(plan));
    if (url === `${BASE}/check`) {
      posts.push(JSON.parse(String(init?.body)));
      return Promise.resolve(json({ status: "queued", run_id: "run-1" }, 202));
    }
    const status = statuses[Math.min(reads, statuses.length - 1)];
    reads += 1;
    return Promise.resolve(json(status));
  }));
  return posts;
}

const idle = { enabled: true, status: "idle", run_id: null, last_run: null };

afterEach(() => vi.unstubAllGlobals());

describe("ContradictionCheck", () => {
  it("says the check is off when Jev is not configured", async () => {
    serve([{ ...idle, enabled: false }]);
    render(<ContradictionCheck workspaceId={WORKSPACE_ID} canRun onFinished={() => {}} />);

    expect(await screen.findByText(/need Jev, which is not configured/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check for contradictions" })).not.toBeInTheDocument();
  });

  it("shows the cost before running, then starts the agreed check", async () => {
    const onFinished = vi.fn();
    const complete = {
      enabled: true, status: "complete", run_id: "run-1",
      last_run: { checked: 4, contradictions: 1, unchanged: 2, failed: 0, limited: false },
    };
    const posts = serve([idle, complete]);
    render(<ContradictionCheck workspaceId={WORKSPACE_ID} canRun onFinished={onFinished} />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Check for contradictions" }));
    expect(await screen.findByText(/compare 4 pairs of related items \(at most 16 requests\)/)).toBeInTheDocument();
    expect(screen.getByText(/2 unchanged pairs are skipped/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Run check" }));

    expect(posts).toEqual([{ revision: PLAN.revision }]);
    expect(await screen.findByText("Checked 4 pairs and found 1 contradiction.")).toBeInTheDocument();
    await waitFor(() => expect(onFinished).toHaveBeenCalled());
  });

  it("offers no run to a viewer", async () => {
    serve([idle]);
    render(<ContradictionCheck workspaceId={WORKSPACE_ID} canRun={false} onFinished={() => {}} />);

    expect(await screen.findByText(/Jev can compare related items/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check for contradictions" })).not.toBeInTheDocument();
  });
});
