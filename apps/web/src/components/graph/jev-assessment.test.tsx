import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { GraphInspector } from "@/components/graph/graph-inspector";
import { JevAssessment, jevAssessment } from "@/components/graph/jev-assessment";
import type { GraphEdgeDetails } from "@/lib/api-types";

const legacy = "Jev judged that '#33 Us 28/pruning agent' depends on '#12 US-14: render workspace knowledge base as a visual graph' (probability 42%, model jev-1.14.0).";

function mount(content = legacy, origin = "agent") {
  const endpoint = { key: "Issue:1", id: 1, type: "Issue", title: "Pruning agent", content: null, attributes: {}, origins: [] };
  const details: GraphEdgeDetails = {
    key: "edge", type: "AGENT_RELATIONSHIP", title: "Agent relationship", content,
    source: endpoint, target: { ...endpoint, key: "Issue:2", title: "Visual graph" },
    attributes: { origin, relationship_type: "DEPENDS_ON", confidence: 0.42 }, origins: [],
  };
  return render(<GraphInspector selection={{ kind: "edge", edge: { source: endpoint.key, target: details.target.key, type: details.type } }} state={{ kind: "edge", details }} onClose={vi.fn()} />);
}

describe("Jev assessment presentation", () => {
  it("replaces stored boilerplate with a compact assessment and confidence", () => {
    const { container } = mount();
    expect(screen.getByRole("region", { name: "Jev assessment" })).toBeVisible();
    expect(screen.getByText("42% confidence")).toBeVisible();
    expect(screen.getByRole("button", { name: "Pruning agent" })).toBeVisible();
    expect(container.textContent).not.toContain("Jev judged");
    expect(container.textContent).not.toContain("jev-1.14.0");
    expect(screen.queryByRole("region", { name: "Evidence" })).not.toBeInTheDocument();
  });

  it("preserves explicit reference matches and handles apostrophes in titles", () => {
    mount("Jev judged that 'Alice's change' depends on 'Bob's issue' (probability 42%, model jev-1.14.0). Explicit references: text mentions CORTEX-12.");
    fireEvent.click(screen.getByText("Reference matches"));
    expect(screen.getByText("text mentions CORTEX-12.")).toBeVisible();
  });

  it("keeps real evidence and manual relationship text unchanged", () => {
    const evidence = "The issue explicitly links to the prerequisite implementation.";
    const { unmount } = mount(evidence);
    expect(screen.getByRole("region", { name: "Evidence" })).toHaveTextContent(evidence);
    unmount();
    mount(legacy, "manual");
    expect(screen.getByRole("region", { name: "Evidence" })).toHaveTextContent(legacy);
  });

  it("avoids repeating the assessment already shown on review cards", () => {
    const { container } = render(<JevAssessment assessment={jevAssessment(legacy)!} compact />);
    expect(container).toBeEmptyDOMElement();
  });

  it("accepts old summaries and uses current structured confidence when available", () => {
    expect(jevAssessment("Jev judged that 'A' depends on 'B' (probability 55%).", 0)).toMatchObject({ confidence: 0 });
    expect(jevAssessment(legacy, Number.NaN)).toMatchObject({ confidence: 42 });
    expect(jevAssessment("Jev judged that 'A' depends on 'B' (probability 142%).")).toBeNull();
    expect(jevAssessment("A genuine supporting excerpt.")).toBeNull();
  });
});
