import { describe, expect, it } from "vitest";

import type { WorkspaceFlag } from "@/lib/api-types";
import { flagMarkers } from "@/lib/flag-markers";

function flag(id: string, keys: string[], over: Partial<WorkspaceFlag> = {}): WorkspaceFlag {
  return {
    id,
    rule: "STALE",
    label: "Out of date",
    severity: "LOW",
    summary: id,
    targets: keys.map((key) => ({ key, type: "Issue", title: key, url: null })),
    evidence: [],
    review: null,
    ...over,
  };
}

describe("flagMarkers (T-31.1)", () => {
  it("marks every node an awaiting flag is about", () => {
    const markers = flagMarkers([flag("a", ["Issue:1", "PullRequest:2"])]);
    expect([...markers.keys()]).toEqual(["Issue:1", "PullRequest:2"]);
  });

  it("keeps the most serious severity when a node has several flags", () => {
    const markers = flagMarkers([
      flag("a", ["Issue:1"]),
      flag("b", ["Issue:1"], { severity: "HIGH" }),
    ]);
    expect(markers.get("Issue:1")?.severity).toBe("HIGH");
    expect(markers.get("Issue:1")?.flags.map((item) => item.id)).toEqual(["a", "b"]);
  });

  it("drops reviewed flags, so a resolved issue loses its warning", () => {
    const reviewed = flag("a", ["Issue:1"], {
      review: { decision: "resolved", reason: null, reviewed_by_name: "Aryan", reviewed_at: "2026-12-09T00:00:00Z" },
    });
    expect(flagMarkers([reviewed]).size).toBe(0);
  });

  it("does not mark an item that has left the graph", () => {
    const gone = flag("a", ["Issue:1"]);
    gone.targets[0].present = false;
    expect(flagMarkers([gone]).size).toBe(0);
  });
});
