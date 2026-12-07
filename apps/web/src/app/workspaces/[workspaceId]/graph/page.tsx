import type { Metadata } from "next";

import { isCitationNodeKey } from "@/lib/assistant-client";
import { GraphExplorer } from "@/components/graph/graph-explorer";

export const metadata: Metadata = {
  title: "Graph Explorer | Cortex",
  description: "View a Cortex workspace's knowledge base as a visual graph.",
};

export default async function GraphPage({
  params,
  searchParams,
}: PageProps<"/workspaces/[workspaceId]/graph">) {
  const { workspaceId } = await params;
  const { node } = await searchParams;
  const focusNodeKey = isCitationNodeKey(node) ? node : undefined;
  return <GraphExplorer workspaceId={workspaceId} focusNodeKey={focusNodeKey} />;
}
