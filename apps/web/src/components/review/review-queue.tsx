"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { ReviewIcon } from "@/components/navigation/sidebar-icons";
import { Button, buttonClassName } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { FeedbackAlert } from "@/components/ui/feedback-alert";
import { PageHeader, PageShell } from "@/components/ui/page-layout";
import type { FlagRule, FlagSeverity, WorkspaceFlag } from "@/lib/api-types";
import { formatAbsoluteTime, formatRelativeTime } from "@/lib/relative-time";
import { routes } from "@/lib/routes";
import { useWorkspaceFlags } from "@/lib/use-workspace-flags";

// Preserve the detector's order. Evidence stays visible for the selected finding;
// selection and filters are local navigation, not persisted review decisions.
const severityStyles: Record<FlagSeverity, string> = {
  HIGH: "text-red-300",
  MEDIUM: "text-amber-200",
  LOW: "text-muted",
};

const severityWords: Record<FlagSeverity, string> = {
  HIGH: "High",
  MEDIUM: "Medium",
  LOW: "Low",
};

function FlagTargets({ flag }: { flag: WorkspaceFlag }) {
  return (
    <ul className="mt-4 flex flex-wrap gap-2">
      {flag.targets.map((target) => (
        <li key={target.key}>
          {target.url ? (
            <a
              href={target.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-border/30 bg-surface-raised px-2.5 py-1.5 text-xs text-muted transition-colors hover:border-border hover:text-foreground"
            >
              <span className="truncate">{target.title}</span>
              <span className="shrink-0 font-mono text-[0.625rem] text-subtle">
                {target.type}
              </span>
              <span className="sr-only"> (opens source in a new tab)</span>
            </a>
          ) : (
            <span className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-border/30 bg-surface-raised px-2.5 py-1.5 text-xs text-muted">
              <span className="truncate">{target.title}</span>
              <span className="shrink-0 font-mono text-[0.625rem] text-subtle">
                {target.type}
              </span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function FlagEvidenceList({ flag }: { flag: WorkspaceFlag }) {
  if (flag.evidence.length === 0) return <p className="mt-4 text-sm text-subtle">No supporting details were returned for this finding.</p>;
  return (
    <div className="mt-6">
      <p className="text-xs font-medium text-muted">
        Why this was flagged
      </p>
      <dl className="mt-3 divide-y divide-border/15">
        {flag.evidence.map((item) => (
          <div key={item.label} className="grid gap-1 py-3 text-sm leading-6">
            <dt className="text-xs text-subtle">{item.label}:</dt>
            <dd className="break-words text-muted">{item.detail}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function ReviewQueue({ workspaceId }: { workspaceId: string }) {
  return <ReviewQueueContent key={workspaceId} workspaceId={workspaceId} />;
}

function ReviewQueueContent({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const { state, refresh, isChecking } = useWorkspaceFlags(workspaceId);
  const [search, setSearch] = useState("");
  const [rule, setRule] = useState<FlagRule | "all">("all");
  const [priority, setPriority] = useState<FlagSeverity | "all">("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);
  const rowRefs = useRef(new Map<string, HTMLButtonElement>());
  const detailId = useId();

  useEffect(() => {
    if (state.kind === "error" && state.status === 401) router.replace("/login");
  }, [router, state]);

  const flags = state.kind === "ready" ? state.data.flags : [];
  const generatedAt = state.kind === "ready" ? state.data.generated_at : null;
  const query = search.trim().toLocaleLowerCase();
  const visible = flags.filter((flag) =>
    (rule === "all" || flag.rule === rule)
    && (priority === "all" || flag.severity === priority)
    && [flag.summary, flag.label, ...flag.targets.map((target) => target.title)]
      .join(" ").toLocaleLowerCase().includes(query),
  );
  const selected = visible.find((flag) => flag.id === selectedId) ?? visible[0];
  const selectedIndex = selected ? visible.indexOf(selected) : -1;
  const hasFilters = Boolean(query) || rule !== "all" || priority !== "all";

  function clearFilters() {
    setSearch("");
    setRule("all");
    setPriority("all");
    setMobileDetailOpen(false);
  }

  function navigateList(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    let next = index;
    if (event.key === "ArrowDown" || event.key === "j") next = Math.min(index + 1, visible.length - 1);
    else if (event.key === "ArrowUp" || event.key === "k") next = Math.max(index - 1, 0);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = visible.length - 1;
    else return;
    event.preventDefault();
    setSelectedId(visible[next].id);
    rowRefs.current.get(visible[next].id)?.focus();
  }

  const controlClass = "min-h-11 rounded-md border-0 bg-transparent px-2 text-xs text-muted hover:bg-surface/40 focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 [&>option]:bg-background";

  return (
    <PageShell>
      <PageHeader
        headingId="review-title"
        title="Review queue"
        description="Investigate outdated information, contradictions, and gaps in evidence."
        action={
          <Button type="button" size="small" variant="ghost" onClick={refresh} disabled={isChecking}>
            {isChecking ? "Checking…" : "Check again"}
          </Button>
        }
      />

      {state.kind === "loading" ? <p role="status" className="mt-8 text-sm text-muted">Checking this workspace…</p> : null}
      {state.kind === "error" ? (
        <div className="mt-8 max-w-2xl">
          <FeedbackAlert message={state.message} />
          <button type="button" onClick={refresh} className="mt-4 min-h-11 text-sm text-accent-bright">Try again</button>
        </div>
      ) : null}

      {state.kind === "ready" ? (
        <section aria-labelledby="open-review-heading" className="mt-8">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 text-xs">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h2 id="open-review-heading" className="font-medium text-muted">Findings</h2>
              <p className="text-subtle">{flags.length} {flags.length === 1 ? "signal needs" : "signals need"} review</p>
            </div>
            {generatedAt ? <p className="text-subtle">Last checked <span title={formatAbsoluteTime(generatedAt) ?? undefined}>{formatRelativeTime(generatedAt)}</span></p> : null}
          </div>

          {state.data.truncated ? (
            <div role="status" className="mb-4 rounded-lg border border-amber-400/20 bg-amber-400/5 px-4 py-3 text-xs leading-5 text-amber-200">
              <p className="font-medium">Check incomplete</p>
              <p>This workspace is larger than one check can cover, so these findings come from part of it.</p>
            </div>
          ) : null}

          {flags.length === 0 ? (
            <EmptyState
              icon={<ReviewIcon className="size-5" />}
              title={state.data.truncated ? "No findings in the checked portion" : "Nothing needs review"}
              description={state.data.truncated ? "The rest of this workspace has not been checked. This result does not mean the whole workspace is clear." : "No review signals were found in the indexed sources checked."}
              action={<Link href={routes.workspace.sources(workspaceId)} className={buttonClassName({ variant: "ghost", size: "small", className: "mt-4" })}>Review indexed sources</Link>}
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-y border-border/25 py-1.5">
                <label className="w-full sm:w-60">
                  <span className="sr-only">Search findings</span>
                  <input type="search" placeholder="Search findings…" value={search} onChange={(event) => { setSearch(event.target.value); setMobileDetailOpen(false); }} className={`${controlClass} w-full text-foreground placeholder:text-subtle`} />
                </label>
                <label>
                  <span className="sr-only">Finding type</span>
                  <select value={rule} onChange={(event) => { setRule(event.target.value as FlagRule | "all"); setMobileDetailOpen(false); }} className={controlClass}>
                    <option value="all">All types</option>
                    <option value="STALE">Out of date</option>
                    <option value="CONTRADICTED">Contradicted</option>
                    <option value="THIN">Thinly supported</option>
                  </select>
                </label>
                <label>
                  <span className="sr-only">Priority</span>
                  <select value={priority} onChange={(event) => { setPriority(event.target.value as FlagSeverity | "all"); setMobileDetailOpen(false); }} className={controlClass}>
                    <option value="all">All priorities</option>
                    <option value="HIGH">High</option>
                    <option value="MEDIUM">Medium</option>
                    <option value="LOW">Low</option>
                  </select>
                </label>
              </div>
              {hasFilters ? (
                <div className="flex items-center justify-between gap-3 pt-2 text-xs text-muted">
                  <p role="status">Showing {visible.length} of {flags.length} findings</p>
                  <button type="button" onClick={clearFilters} className="min-h-11 px-2 text-accent-bright">Clear filters</button>
                </div>
              ) : null}
              {selected ? (
                <div className="grid min-w-0 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
                  <div className={`${mobileDetailOpen ? "hidden lg:block" : ""} min-w-0 lg:border-r lg:border-border/20`}>
                    <p className="hidden px-3 py-3 text-xs text-subtle lg:block">↑ ↓ or J / K to move between findings</p>
                    <ol aria-label="Review findings" className="divide-y divide-border/15 lg:max-h-[65vh] lg:overflow-y-auto">
                      {visible.map((flag, index) => (
                        <li key={flag.id}>
                          <button
                            ref={(element) => { if (element) rowRefs.current.set(flag.id, element); else rowRefs.current.delete(flag.id); }}
                            type="button"
                            aria-label={flag.summary}
                            aria-current={selected.id === flag.id ? "true" : undefined}
                            aria-controls={detailId}
                            onKeyDown={(event) => navigateList(event, index)}
                            onClick={() => {
                              setSelectedId(flag.id);
                              setMobileDetailOpen(true);
                              if (window.matchMedia?.("(max-width: 63.999rem)").matches) {
                                requestAnimationFrame(() => document.getElementById(`${detailId}-title`)?.focus());
                              }
                            }}
                            className="w-full border-l-2 border-transparent px-3 py-4 text-left transition-colors hover:bg-surface/35 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent-bright aria-[current=true]:border-accent-bright aria-[current=true]:bg-surface/60"
                          >
                            <span className="line-clamp-2 text-sm leading-6 text-foreground">{flag.summary}</span>
                            <span className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                              <span className="text-subtle">{flag.label}</span>
                              <span className={severityStyles[flag.severity]}>{severityWords[flag.severity]} priority</span>
                            </span>
                          </button>
                        </li>
                      ))}
                    </ol>
                  </div>
                  <article id={detailId} aria-labelledby={`${detailId}-title`} className={`${mobileDetailOpen ? "" : "hidden lg:block"} min-w-0 px-1 py-5 lg:sticky lg:top-6 lg:self-start lg:px-6`}>
                    <button type="button" onClick={() => { setMobileDetailOpen(false); requestAnimationFrame(() => rowRefs.current.get(selected.id)?.focus()); }} className="mb-4 min-h-11 text-xs text-muted lg:hidden">← Back to findings</button>
                    <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
                      <span className={severityStyles[selected.severity]}>{severityWords[selected.severity]} priority</span>
                      <div className="flex items-center gap-1">
                        <span className="mr-2 text-subtle">{selectedIndex + 1} of {visible.length}</span>
                        <Button size="small" variant="ghost" aria-label="Previous finding" disabled={selectedIndex === 0} onClick={() => setSelectedId(visible[selectedIndex - 1].id)}>↑</Button>
                        <Button size="small" variant="ghost" aria-label="Next finding" disabled={selectedIndex === visible.length - 1} onClick={() => setSelectedId(visible[selectedIndex + 1].id)}>↓</Button>
                      </div>
                    </div>
                    <h3 tabIndex={-1} id={`${detailId}-title`} className="mt-4 break-words text-base font-medium leading-7 text-foreground">{selected.summary}</h3>
                    <p className="mt-2 text-xs text-subtle">{selected.label}</p>
                    <h4 className="mt-6 text-xs font-medium text-muted">Related artifacts</h4>
                    <FlagTargets flag={selected} />
                    <FlagEvidenceList flag={selected} />
                  </article>
                </div>
              ) : <p className="py-12 text-center text-sm text-muted">No findings match these filters.</p>}
            </>
          )}
        </section>
      ) : null}
    </PageShell>
  );
}
