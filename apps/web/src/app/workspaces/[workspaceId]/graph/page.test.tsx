import { describe, expect, it } from "vitest";
import GraphPage from "./page";

describe("graph citation route", () => {
  it.each(["Issue:42", "DocumentSection:upload/abc/0", "Message:slack/C1/123.456:reply"])("opens the exact target %s", async (node) => {
    const page = await GraphPage({ params: Promise.resolve({ workspaceId: "w1" }), searchParams: Promise.resolve({ node }) });
    expect(page.props).toMatchObject({ workspaceId: "w1", focusNodeKey: node });
  });
  it.each(["Unknown:42", "Issue:", ["Issue:42", "Issue:43"], "Issue:42\nother"])("ignores malformed or ambiguous targets", async (node) => {
    const page = await GraphPage({ params: Promise.resolve({ workspaceId: "w1" }), searchParams: Promise.resolve({ node }) });
    expect(page.props.focusNodeKey).toBeUndefined();
  });
});
