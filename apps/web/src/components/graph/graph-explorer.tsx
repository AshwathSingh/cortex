"use client";

import { useEffect, useState } from "react";

import { subscribeSourceRemovals } from "@/lib/workspace-data-events";
import { GraphSyncStatus } from "@/components/graph/graph-sync-status";
import { GraphView } from "@/components/graph/graph-view";
import { PageHeader } from "@/components/ui/page-layout";
import { useWorkspace } from "@/components/workspaces/workspace-context";

export function GraphExplorer({ workspaceId }: { workspaceId: string }) {
  const { workspace } = useWorkspace();
  const canEditGraph = workspace?.permissions.includes("sources.write") ?? false;
  // Bumped when an ingestion lands new data. The canvas is fetched once on
  // mount, so without this a finished re-sync would leave it showing the graph
  // from before the sync it just reported.
  const [graphVersion, setGraphVersion] = useState(0);
  useEffect(() => subscribeSourceRemovals(workspaceId, () => setGraphVersion((version) => version + 1)), [workspaceId]);

  return (
    <main
      aria-labelledby="graph-title"
      className="flex h-[calc(100dvh-var(--cortex-mobile-header-height))] min-h-[36rem] flex-col overflow-hidden lg:h-dvh lg:min-h-[42rem]"
    >
      <div className="shrink-0 border-b border-[var(--cortex-graph-divider)] px-[var(--cortex-page-gutter)] py-6 sm:py-8">
        <PageHeader
          headingId="graph-title"
          eyebrow="Workspace map"
          title="Graph"
          description="Explore the people and work connected in this workspace."
          action={
            <GraphSyncStatus
              workspaceId={workspaceId}
              onGraphChanged={() => setGraphVersion((version) => version + 1)}
            />
          }
        />
      </div>

      <GraphView
        workspaceId={workspaceId}
        reloadToken={graphVersion}
        canEdit={canEditGraph}
      />
    </main>
  );
}
