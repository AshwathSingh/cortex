import { CortexMark } from "@/components/brand/cortex-mark";
import type { AssistantCitation } from "@/lib/assistant-client";

import type { AssistantTurn } from "./assistant-conversation-context";

const followUpSuggestions = [
  "Trace the related decisions",
  "Show the supporting sources",
  "Find possible contradictions",
];

function CopyIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="size-3.5">
      <rect x="6.5" y="6.5" width="9" height="9" rx="2" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5 12.5h-.5a2 2 0 0 1-2-2v-6a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2V5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="size-3.5">
      <path d="m4.5 10.25 3.4 3.4 7.6-7.6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function initialsFor(label: string) {
  const initials = label
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase();
  return initials || "Y";
}

export function AssistantConversationTurn({
  turn,
  turnIndex,
  userLabel,
  isCopied,
  isLatest = true,
  selectedReferenceId,
  onInspectReference,
  onCopy,
  onRetry,
  onSelectSuggestion,
  onFocusComposer,
}: {
  turn: AssistantTurn;
  turnIndex: number;
  userLabel: string;
  isCopied: boolean;
  isLatest?: boolean;
  selectedReferenceId?: string;
  onInspectReference: (reference: AssistantCitation, trigger: HTMLButtonElement) => void;
  onCopy: () => void;
  onRetry: () => void;
  onSelectSuggestion: (suggestion: string) => void;
  onFocusComposer: () => void;
}) {
  return (
    <article id={`assistant-turn-${turn.id}`} aria-label={`Conversation turn ${turnIndex + 1}`} tabIndex={-1} className="scroll-mt-4 focus-visible:outline-2 focus-visible:outline-accent-bright">
      <section aria-label="Your message" className="grid grid-cols-[2rem_minmax(0,1fr)] gap-3">
        <span aria-hidden="true" className="grid size-8 place-items-center rounded-lg border border-border/25 bg-surface/55 font-mono text-[0.625rem] font-semibold text-muted">
          {initialsFor(userLabel)}
        </span>
        <div className="min-w-0 pt-0.5">
          <p className="text-sm font-semibold text-foreground">
            {userLabel}
            {userLabel !== "You" ? <span className="ml-2 text-xs font-normal text-subtle">You</span> : null}
          </p>
          <p className="mt-1 break-words whitespace-pre-wrap text-sm leading-7 text-foreground">{turn.question}</p>
        </div>
      </section>

      <section aria-label="Cortex response" className="mt-5 grid grid-cols-[2rem_minmax(0,1fr)] gap-3">
        <CortexMark className="size-8" />
        <div className="min-w-0 pt-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">Cortex</h3>

          </div>

          {turn.status === "pending" ? (
            <p role="status" className="mt-3 text-sm leading-7 text-muted">
              Finding relevant workspace evidence…
            </p>
          ) : null}

          {turn.status === "cancelled" ? (
            <div className="mt-3 text-sm text-subtle">
              <p>Stopped waiting for this response.</p>
              <button type="button" onClick={onRetry} className="mt-2 min-h-9 rounded-md px-2 text-xs text-muted hover:bg-surface/40">Retry question</button>
            </div>
          ) : null}

          {turn.status === "error" ? (
            <div role="alert" className="mt-3 rounded-lg border border-red-400/25 bg-red-500/5 px-3 py-2.5 text-sm text-red-200">
              <p>{turn.error ?? "The assistant could not answer this question."}</p>
              <button type="button" onClick={onRetry} className="mt-2 min-h-9 rounded-md border border-border/30 px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-surface/60">
                Try again
              </button>
            </div>
          ) : null}

          {turn.status === "complete" ? (
            <>
              <p className="mt-3 break-words whitespace-pre-wrap text-sm leading-7 text-muted">{turn.answer}</p>

              {turn.references.length > 0 ? (
                <nav aria-label={`References for question ${turnIndex + 1}`} className="mt-4">
                  <h4 className="text-xs font-medium text-subtle">Supporting evidence</h4>
                  <ol className="mt-2 flex flex-wrap gap-2">
                    {turn.references.map((reference, index) => (
                      <li key={`${reference.kind}:${reference.id}`} className="min-w-0 max-w-full">
                        <button
                          type="button"
                          aria-label={`Inspect ${reference.label}`}
                          aria-controls="assistant-evidence-panel"
                          aria-expanded={selectedReferenceId === reference.id}
                          onClick={(event) => onInspectReference(reference, event.currentTarget)}
                          className="inline-flex min-h-11 max-w-full sm:min-h-9 items-center gap-2 rounded-md border border-border/25 px-2.5 text-xs text-muted transition-colors hover:bg-surface/50 hover:text-foreground aria-expanded:border-border/60 aria-expanded:bg-surface/50"
                        >
                          <span aria-hidden="true" className="font-mono text-subtle">{index + 1}</span>
                          <span className="truncate">{reference.label}</span>
                        </button>
                      </li>
                    ))}
                  </ol>
                </nav>
              ) : null}

              <div className="mt-4 flex items-center gap-2 border-t border-border/15 pt-3">
                <button type="button" onClick={onCopy} className="inline-flex min-h-9 items-center gap-1.5 rounded-md px-2 text-[0.6875rem] font-medium text-subtle transition-colors hover:bg-surface/55 hover:text-foreground">
                  {isCopied ? <CheckIcon /> : <CopyIcon />}
                  {isCopied ? "Copied" : "Copy answer"}
                </button>
                <button type="button" onClick={onFocusComposer} className="min-h-9 rounded-md px-2 text-[0.6875rem] font-medium text-subtle transition-colors hover:bg-surface/55 hover:text-foreground">
                  Ask a follow-up
                </button>
              </div>

              {isLatest ? <section aria-labelledby={`follow-up-heading-${turn.id}`} className="mt-4">
                <h4 id={`follow-up-heading-${turn.id}`} className="text-xs font-medium text-subtle">Continue exploring</h4>
                <div className="mt-2 flex flex-wrap gap-2">
                  {followUpSuggestions.map((suggestion) => (
                    <button key={suggestion} type="button" onClick={() => onSelectSuggestion(suggestion)} className="min-h-9 rounded-md px-2 text-xs text-muted transition-colors hover:bg-surface/40 hover:text-foreground">
                      {suggestion}
                    </button>
                  ))}
                </div>
              </section> : null}
            </>
          ) : null}
        </div>
      </section>
    </article>
  );
}
