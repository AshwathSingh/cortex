import Link from "next/link";

import type { AssistantCitation } from "@/lib/assistant-client";
import { routes } from "@/lib/routes";

export function AssistantEvidencePanel({
  reference, question, workspaceId, onClose,
}: {
  reference: AssistantCitation;
  question: string;
  workspaceId: string;
  onClose: () => void;
}) {
  const href = reference.kind === "graph"
    ? `${routes.workspace.graph(workspaceId)}${reference.node_key ? `?${new URLSearchParams({ node: reference.node_key })}` : ""}`
    : routes.workspace.sources(workspaceId);

  return (
    <aside
      id="assistant-evidence-panel"
      aria-labelledby="assistant-evidence-heading"
      onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); onClose(); } }}
      className="flex min-h-0 w-full shrink-0 flex-col border-border/20 bg-surface/15 lg:w-80 lg:border-l xl:w-96"
    >
      <div className="flex min-h-14 items-center justify-between gap-3 border-b border-border/20 px-5">
        <h2 id="assistant-evidence-heading" tabIndex={-1} className="text-sm font-medium text-foreground">Evidence</h2>
        <button type="button" onClick={onClose} aria-label="Close evidence" className="min-h-11 rounded-md px-2 text-xs text-muted hover:text-foreground">Close ×</button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
        <p className="text-xs text-subtle">From this question</p>
        <p className="mt-2 break-words text-sm leading-6 text-muted">{question}</p>
        <div className="mt-6 border-t border-border/20 pt-5">
          <h3 className="break-words text-sm font-medium leading-6 text-foreground">{reference.label}</h3>
          <p className="mt-4 text-xs text-subtle">{reference.node_key ? "Source excerpt" : "Source details"}</p>
          <blockquote className="mt-2 break-words whitespace-pre-wrap border-l-2 border-border/35 pl-3 text-sm leading-7 text-muted">{reference.description}</blockquote>
          <Link href={href} className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-md text-xs text-accent-bright hover:text-foreground">
            {reference.kind === "graph" ? reference.node_key ? "Open artifact in graph" : "Browse graph" : "Browse sources"}
            <span aria-hidden="true">↗</span>
          </Link>
        </div>
      </div>
    </aside>
  );
}
