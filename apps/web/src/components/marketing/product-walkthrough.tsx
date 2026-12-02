"use client";

import { useRef, useState } from "react";

import {
  GraphIcon,
  ReviewIcon,
  SourcesIcon,
} from "@/components/navigation/sidebar-icons";

const views = [
  {
    name: "Sources",
    icon: SourcesIcon,
    title: "Bring your work together.",
    description:
      "Choose repositories, channels, or documents to add. Source status shows what has synced and what needs attention.",
  },
  {
    name: "Graph",
    icon: GraphIcon,
    title: "Follow the context.",
    description:
      "Search the map of your project. Select an item to read its details and open the original source where available.",
  },
  {
    name: "Review",
    icon: ReviewIcon,
    title: "Know what needs a closer look.",
    description:
      "Inspect items flagged as stale, potentially contradictory, or short on evidence. Each flag explains why it appeared.",
  },
] as const;

export function ProductWalkthrough() {
  const [selected, setSelected] = useState(0);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const view = views[selected];

  return (
    <div className="mt-6">
      <div
        role="tablist"
        aria-label="Explore Cortex"
        className="flex gap-2 border-b border-border/30 sm:gap-5"
      >
        {views.map((item, index) => (
          <button
            key={item.name}
            ref={(element) => {
              tabs.current[index] = element;
            }}
            id={`product-tab-${index}`}
            type="button"
            role="tab"
            aria-selected={selected === index}
            aria-controls={`product-panel-${index}`}
            tabIndex={selected === index ? 0 : -1}
            onClick={() => setSelected(index)}
            onKeyDown={(event) => {
              let next = index;
              if (event.key === "ArrowRight") next = (index + 1) % views.length;
              else if (event.key === "ArrowLeft")
                next = (index + views.length - 1) % views.length;
              else if (event.key === "Home") next = 0;
              else if (event.key === "End") next = views.length - 1;
              else return;
              event.preventDefault();
              setSelected(next);
              tabs.current[next]?.focus();
            }}
            className="-mb-px flex min-h-12 items-center gap-2 border-b-2 border-transparent px-2 text-sm font-medium text-muted transition-colors hover:text-foreground aria-selected:border-accent-bright aria-selected:text-foreground sm:px-3"
          >
            <item.icon className="size-4" />
            {item.name}
          </button>
        ))}
      </div>
      {views.map((item, index) => (
        <div
          key={item.name}
          id={`product-panel-${index}`}
          role="tabpanel"
          aria-labelledby={`product-tab-${index}`}
          hidden={selected !== index}
          tabIndex={0}
          className="rounded-sm pt-6"
        >
          {selected === index && (
            <>
              <h3 className="text-lg font-medium tracking-[-0.02em]">
                {view.title}
              </h3>
              <p className="mt-2 max-w-2xl text-base leading-7 text-muted">
                {view.description}
              </p>
              <figure className="mt-5 overflow-hidden rounded-lg border border-border/25 bg-surface/40">
                <figcaption className="flex items-center justify-between border-b border-border/20 px-5 py-3 text-xs text-muted">
                  <span>Atlas workspace / {view.name}</span>
                  <span className="text-subtle">Example</span>
                </figcaption>
                <div className="min-h-[15rem] p-5 sm:p-6">
                  {selected === 0 && <SourcesPreview />}
                  {selected === 1 && <GraphPreview />}
                  {selected === 2 && <ReviewPreview />}
                </div>
              </figure>
            </>
          )}
        </div>
      ))}
    </div>
  );
}

function SourcesPreview() {
  return (
    <ul className="divide-y divide-border/20">
      {[
        { name: "atlas / platform", type: "GitHub repository" },
        { name: "#engineering", type: "Slack channel" },
        { name: "Architecture.docx", type: "Uploaded document" },
      ].map((source) => (
        <li
          key={source.name}
          className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-4 first:pt-1 last:pb-1"
        >
          <div>
            <p className="text-sm font-medium">{source.name}</p>
            <p className="mt-1 text-xs text-muted">{source.type}</p>
          </div>
          <span className="text-xs text-muted">Synced</span>
        </li>
      ))}
    </ul>
  );
}

function GraphPreview() {
  return (
    <div className="grid gap-6 sm:grid-cols-[1fr_1fr] sm:items-center">
      <svg
        role="img"
        aria-label="Maya is connected to the pull request she authored"
        viewBox="0 0 320 160"
        className="mx-auto w-full max-w-xs"
        fill="none"
      >
        <path
          d="m82 66 156 28"
          stroke="var(--cortex-graph-edge-hub)"
          strokeWidth="1.5"
        />
        <circle cx="82" cy="66" r="8" fill="var(--cortex-graph-author)" />
        <path
          d="m238 83 11 11-11 11-11-11Z"
          fill="var(--cortex-graph-pull-request)"
        />
        <g fill="var(--cortex-text-muted)" fontSize="12" textAnchor="middle">
          <text x="82" y="98">
            Maya
          </text>
          <text x="238" y="127">
            PR #42
          </text>
          <text x="171" y="58" fontSize="10">
            authored
          </text>
        </g>
      </svg>
      <div className="border-t border-border/25 pt-4 sm:border-l sm:border-t-0 sm:pl-6 sm:pt-0">
        <p className="text-xs text-muted">Pull request #42</p>
        <p className="mt-2 text-sm font-medium">
          Add retries for failed requests
        </p>
        <p className="mt-3 text-sm leading-6 text-muted">
          Retries temporary failures so a brief timeout doesn’t interrupt a
          sync.
        </p>
        <p className="mt-3 text-xs text-accent-bright">
          Source: atlas / platform on GitHub
        </p>
      </div>
    </div>
  );
}

function ReviewPreview() {
  return (
    <div className="max-w-xl">
      <p className="text-xs text-muted">Stale item</p>
      <p className="mt-3 text-base font-medium">
        Issue #18 · Investigate request timeouts
      </p>
      <p className="mt-2 text-sm leading-6 text-muted">
        This issue is still open and may need a fresh look.
      </p>
      <div className="mt-5 border-l-2 border-border/30 pl-4">
        <p className="text-xs font-medium text-muted">Why this was flagged</p>
        <p className="mt-2 text-sm leading-6 text-muted">
          Open for 120 days without an update.
        </p>
      </div>
    </div>
  );
}
