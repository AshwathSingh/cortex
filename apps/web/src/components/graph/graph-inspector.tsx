"use client";

import { useId, useState, type ComponentProps, type ReactNode } from "react";

import { JevAssessment, jevAssessment } from "@/components/graph/jev-assessment";

import detailAttributeNames from "../../../../../backend/app/graph/detail-attributes.json";

import type { FlagSeverity, GraphEdge, GraphEdgeDetails, GraphNode, GraphNodeDetails, GraphSelection, WorkspaceFlag } from "@/lib/api-types";
import { routes } from "@/lib/routes";

export type InspectorState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "node"; details: GraphNodeDetails }
  | { kind: "edge"; details: GraphEdgeDetails };

type Connection = { node: GraphNode; edge: GraphEdge; outgoing: boolean };
type Navigate = (selection: Exclude<GraphSelection, null>) => void;
type Tab = "overview" | "connections" | "discussion";

function readable(value: string): string {
  return value.replace(/([a-z])([A-Z])/g, "$1 $2").replaceAll("_", " ").toLowerCase();
}

// Share the API's opt-in metadata policy; retain scalar filtering in the UI.
const DETAIL_ATTRIBUTE_NAMES = new Set(detailAttributeNames);

function isAgentRelationship(details: GraphNodeDetails | GraphEdgeDetails): boolean {
  return "source" in details && (details.attributes.origin === "agent"
    || (!details.attributes.origin && details.type === "AGENT_RELATIONSHIP"));
}

function displayAttributes(attributes: Record<string, unknown>) {
  return Object.entries(attributes).filter(([key, value]) => DETAIL_ATTRIBUTE_NAMES.has(key)
    && (typeof value === "string" || (typeof value === "number" && Number.isFinite(value)))
    && value !== "");
}

function formatValue(key: string, value: unknown): string {
  if (key.endsWith("_at") && typeof value === "string" && !Number.isNaN(Date.parse(value))) return new Date(value).toLocaleString();
  if (key === "confidence" && typeof value === "number") return `${Math.round(value * 100)}%`;
  return String(value);
}

function ArtifactContent({ content, isEdge, isDocument }: { content: string | null; isEdge: boolean; isDocument: boolean }) {
  const [expanded, setExpanded] = useState(false);
  if (!content) return <p className="text-sm leading-6 text-muted">{isEdge ? "No evidence is available." : isDocument ? "Open a section in Connections to read this document." : "No description available."}</p>;
  const compact = content.replace(/^#{1,6}\s+/gm, "").replace(/\s+/g, " ").trim();
  const long = compact.length > 320;
  const cutoff = long ? compact.lastIndexOf(" ", 320) : compact.length;
  return (
    <section aria-label={isEdge ? "Evidence" : "Description"}>
      {isEdge ? <h3 className="mb-2 text-xs font-medium text-muted">Evidence</h3> : null}
      <p className={`break-words text-sm leading-6 text-foreground ${expanded || !long ? "whitespace-pre-wrap" : ""}`}>
        {expanded ? content : long ? `${compact.slice(0, cutoff > 0 ? cutoff : 320)}…` : content}
      </p>
      {long ? <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="mt-2 min-h-8 text-xs font-medium text-muted hover:text-foreground">{expanded ? "Show less" : "Read full content"}</button> : null}
    </section>
  );
}

function MoreDetails({ details }: { details: GraphNodeDetails | GraphEdgeDetails }) {
  const attributes = displayAttributes(details.attributes);
  const origins = details.origins.filter((origin, index, all) => all.findIndex((item) => item.url === origin.url) === index);
  if (!attributes.length && !origins.length && !isAgentRelationship(details)) return null;
  return (
    <details className="mt-6 border-t border-border/25 pt-3">
      <summary className="min-h-8 cursor-pointer text-xs text-muted">More details</summary>
      {isAgentRelationship(details) ? <p className="mt-2 text-xs text-muted">Auto-detected · confidence is an estimate.</p> : null}
      <dl className="mt-3 space-y-2 text-xs">
        {attributes.map(([key, value]) => <div key={key} className="grid grid-cols-[6rem_minmax(0,1fr)] gap-3"><dt className="capitalize text-muted">{readable(key)}</dt><dd className="break-words text-foreground">{formatValue(key, value)}</dd></div>)}
      </dl>
      {origins.length ? <ul aria-label="Source links" className="mt-4 space-y-2">{origins.map((origin) => <li key={origin.url}><a href={origin.url} target="_blank" rel="noopener noreferrer" className="break-words text-xs text-muted underline-offset-4 hover:text-foreground hover:underline">{origin.title}</a></li>)}</ul> : null}
    </details>
  );
}

const SEVERITY_WORDS: Record<FlagSeverity, string> = { HIGH: "High", MEDIUM: "Medium", LOW: "Low" };

/** T-31.2: the open flags on this node, each linking to its row in the review queue. */
function FlagNotice({ flags, workspaceId }: { flags: WorkspaceFlag[]; workspaceId: string }) {
  return (
    <section aria-label="Flagged for review" className="mb-5 rounded-lg border border-[var(--cortex-graph-flag)]/40 bg-[var(--cortex-graph-flag)]/5 px-3 py-3">
      <h3 className="flex items-center gap-2 text-xs font-medium text-foreground">
        <span aria-hidden="true" className="block size-2.5 bg-[var(--cortex-graph-flag)] [clip-path:polygon(50%_0%,100%_100%,0%_100%)]" />
        Flagged for review
      </h3>
      <ul className="mt-2 space-y-2">
        {flags.map((flag) => (
          <li key={flag.id} className="text-xs leading-5">
            <p className="text-muted">{flag.label} · {SEVERITY_WORDS[flag.severity]} priority</p>
            <p className="break-words text-foreground">{flag.summary}</p>
            <a href={`${routes.workspace.review(workspaceId)}?flag=${encodeURIComponent(flag.id)}`} className="inline-flex min-h-8 items-center text-muted underline-offset-4 hover:text-foreground hover:underline">
              Open in review queue
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ConnectionRow({ connection: { node, edge, outgoing }, onNavigate }: { connection: Connection; onNavigate?: Navigate }) {
  return (
    <li className="flex items-start gap-3 border-b border-border/20 py-3 last:border-0">
      <div className="min-w-0 flex-1">
        <button type="button" disabled={!onNavigate} onClick={() => onNavigate?.({ kind: "node", key: node.key })} className="min-h-8 w-full break-words text-left text-sm font-medium hover:text-accent">{node.title}</button>
        <p className="mt-0.5 text-xs text-muted">{outgoing ? "→" : "←"} {readable(edge.relationship_type || edge.type)}{edge.origin === "agent" || (!edge.origin && edge.type === "AGENT_RELATIONSHIP") ? " · Auto-detected" : ""}</p>
      </div>
      <button type="button" disabled={!onNavigate} onClick={() => onNavigate?.({ kind: "edge", edge })} aria-label={`View relationship evidence for ${node.title}`} className="min-h-8 shrink-0 text-xs text-muted hover:text-foreground">Evidence</button>
    </li>
  );
}

function InspectorPanel({ selection, state, onClose, children, onDelete, canEdit = false, connections = [], connectionsTruncated = false, onNavigate, flags = [], workspaceId }: {
  selection: Exclude<GraphSelection, null>;
  state: InspectorState;
  onClose: () => void;
  children?: ReactNode | ((discussionActive: boolean) => ReactNode);
  onDelete?: () => void;
  canEdit?: boolean;
  connections?: Connection[];
  connectionsTruncated?: boolean;
  onNavigate?: Navigate;
  /** T-31.2: open flags on the selected node. */
  flags?: WorkspaceFlag[];
  workspaceId?: string;
}) {
  const [tab, setTab] = useState<Tab>("overview");
  const id = useId();
  const details = state.kind === "node" || state.kind === "edge" ? state.details : null;
  const isEdge = selection.kind === "edge";
  const assessment = state.kind === "edge" && isAgentRelationship(state.details)
    ? jevAssessment(state.details.content, state.details.attributes.confidence)
    : null;
  const status = details?.attributes.state ?? details?.attributes.status;
  const original = details?.origins.find((origin) => origin.key === details.key && !origin.relationship);
  const heading = state.kind === "edge" && details?.attributes.relationship_type
    ? readable(String(details.attributes.relationship_type))
    : details?.title;
  const tabs: { key: Tab; title: string }[] = [
    { key: "overview", title: "Overview" },
    ...(!isEdge ? [{ key: "connections" as const, title: `Connections (${connections.length})` }] : []),
    ...(children ? [{ key: "discussion" as const, title: "Discussion" }] : []),
  ];
  return (
    <aside aria-label={`${isEdge ? "Connection" : "Node"} details`} className="min-w-0 p-1">
      <header className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs capitalize text-muted">{details ? isEdge ? "Relationship" : readable(details.type) : isEdge ? "Connection" : "Artifact"}{typeof status === "string" ? ` · ${readable(status)}` : ""}{details && isAgentRelationship(details) ? " · Auto-detected" : ""}</p>
          <h2 className="mt-2 break-words text-base font-semibold leading-snug">{state.kind === "loading" ? "Loading details…" : heading ?? "Details unavailable"}</h2>
          {original ? <a href={original.url} target="_blank" rel="noopener noreferrer" className="mt-2 inline-flex min-h-8 items-center text-xs text-muted hover:text-foreground">Open original <span aria-hidden="true" className="ml-1">↗</span></a> : null}
        </div>
        <button type="button" onClick={onClose} aria-label="Close details" className="grid size-9 shrink-0 place-items-center rounded-control text-muted hover:bg-surface hover:text-foreground"><span aria-hidden="true">×</span></button>
      </header>

      <div role="tablist" aria-label="Artifact information" className="mt-4 flex gap-4 border-b border-border/30">
        {tabs.map(({ key, title }, index) => <button key={key} id={`${id}-${key}`} type="button" role="tab" aria-selected={tab === key} aria-controls={`${id}-${key}-panel`} tabIndex={tab === key ? 0 : -1} onClick={() => setTab(key)} onKeyDown={(event) => {
          const next = event.key === "ArrowRight" ? (index + 1) % tabs.length : event.key === "ArrowLeft" ? (index - 1 + tabs.length) % tabs.length : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : null;
          if (next === null) return;
          event.preventDefault();
          setTab(tabs[next].key);
          document.getElementById(`${id}-${tabs[next].key}`)?.focus();
        }} className={`min-h-10 border-b-2 text-xs transition-colors ${tab === key ? "border-foreground/70 text-foreground" : "border-transparent text-muted hover:text-foreground"}`}>{title}</button>)}
      </div>

      <div role="tabpanel" id={`${id}-overview-panel`} aria-labelledby={`${id}-overview`} hidden={tab !== "overview"} className="pt-5">
        {state.kind === "loading" ? <p role="status" className="text-sm text-muted">Loading graph details…</p> : null}
        {state.kind === "error" ? <p role="alert" className="text-sm text-danger">{isEdge ? "Evidence details unavailable for this edge" : "Evidence details unavailable for this node"}</p> : null}
        {!isEdge && flags.length > 0 && workspaceId ? <FlagNotice flags={flags} workspaceId={workspaceId} /> : null}
        {details ? <>
          {state.kind === "edge" ? <div className="mb-5 flex flex-col items-start gap-1 text-sm"><button type="button" disabled={!onNavigate} onClick={() => onNavigate?.({ kind: "node", key: state.details.source.key })} className="min-h-8 text-left hover:underline">{state.details.source.title}</button><span className="text-xs text-muted">↓ {readable(String(details.attributes.relationship_type || details.type))}</span><button type="button" disabled={!onNavigate} onClick={() => onNavigate?.({ kind: "node", key: state.details.target.key })} className="min-h-8 text-left hover:underline">{state.details.target.title}</button></div> : null}
          {assessment ? <JevAssessment assessment={assessment} /> : <ArtifactContent content={details.content} isEdge={isEdge} isDocument={details.type === "Document"} />}
          <MoreDetails details={details} />
          {isEdge && canEdit && onDelete ? <details className="mt-4"><summary className="min-h-8 cursor-pointer text-xs text-muted">Manage relationship</summary><button type="button" onClick={onDelete} className="mt-2 min-h-9 text-xs text-danger">Remove relationship</button></details> : null}
        </> : null}
      </div>
      {!isEdge ? <div role="tabpanel" id={`${id}-connections-panel`} aria-labelledby={`${id}-connections`} hidden={tab !== "connections"} className="pt-3">
        {connectionsTruncated ? <p className="py-2 text-xs text-muted">Showing connections in the loaded graph.</p> : null}
        {connections.length ? <ul>{connections.map((connection, index) => <ConnectionRow key={index} connection={connection} onNavigate={onNavigate} />)}</ul> : <p className="py-3 text-sm text-muted">No connections in this view.</p>}
      </div> : null}
      {children ? <div role="tabpanel" id={`${id}-discussion-panel`} aria-labelledby={`${id}-discussion`} hidden={tab !== "discussion"}>{typeof children === "function" ? children(tab === "discussion") : children}</div> : null}
    </aside>
  );
}

export function GraphInspector(props: ComponentProps<typeof InspectorPanel>) {
  const { selection } = props;
  const key = selection.kind === "node" ? selection.key : `${selection.edge.source}|${selection.edge.type}|${selection.edge.target}`;
  return <InspectorPanel key={key} {...props} />;
}
