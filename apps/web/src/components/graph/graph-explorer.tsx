"use client";

import { useEffect, useState } from "react";

import { subscribeSourceRemovals } from "@/lib/workspace-data-events";
import { GraphSyncStatus } from "@/components/graph/graph-sync-status";
import { GraphView } from "@/components/graph/graph-view";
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
      <header className="flex flex-col items-start justify-between gap-4 border-b sm:flex-row sm:items-end sm:gap-8 border-[var(--cortex-graph-divider)] px-7 py-5">
        <div>
          <p className="text-[0.65rem] font-semibold uppercase tracking-[0.2em] text-subtle">
            Workspace map
          </p>
          <h1
            id="graph-title"
            className="mt-1.5 text-2xl font-semibold tracking-[-0.035em] text-foreground"
          >
            Graph
          </h1>
        </div>
        <div className="flex flex-col items-start gap-2 pb-1 sm:items-end">
          <p className="text-sm text-muted">
            Explore the people and work connected in this workspace.
          </p>
          <GraphSyncStatus
            workspaceId={workspaceId}
            onGraphChanged={() => setGraphVersion((version) => version + 1)}
          />
        </div>
      </header>

      <GraphView
        workspaceId={workspaceId}
        reloadToken={graphVersion}
        canEdit={canEditGraph}
      />
    </main>
  );
}
