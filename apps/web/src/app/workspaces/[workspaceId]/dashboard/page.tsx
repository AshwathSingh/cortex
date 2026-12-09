import type { Metadata } from "next";

import { WorkspaceDashboard } from "@/components/workspaces/workspace-dashboard";

export const metadata: Metadata = {
  title: "Dashboard | Cortex",
  description: "Workspace graph and integration statistics.",
};

export default async function DashboardPage({
  params,
}: PageProps<"/workspaces/[workspaceId]/dashboard">) {
  const { workspaceId } = await params;
  return <WorkspaceDashboard workspaceId={workspaceId} />;
}
