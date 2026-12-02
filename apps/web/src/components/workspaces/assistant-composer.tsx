import Link from "next/link";
import type { RefObject } from "react";

import { MAX_ASSISTANT_QUESTION_LENGTH } from "@/lib/assistant-client";
import { routes } from "@/lib/routes";

export function AssistantComposer({
  inputRef, workspaceId, workspaceName, prompt, hasMessages, isSubmitting, onPromptChange, onSubmit, onCancel,
}: {
  inputRef: RefObject<HTMLTextAreaElement | null>;
  workspaceId: string;
  workspaceName: string | null;
  prompt: string;
  hasMessages: boolean;
  isSubmitting: boolean;
  onPromptChange: (value: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  return (
    <div className={hasMessages ? "shrink-0 pb-3 pt-4" : "mt-9"}>
      <form
        onSubmit={(event) => { event.preventDefault(); if (!isSubmitting) onSubmit(); }}
        aria-label="Ask Cortex"
        aria-busy={isSubmitting}
        autoComplete="off"
        className={hasMessages ? "rounded-xl border border-border/30 bg-composer transition-colors focus-within:border-border/65" : "relative z-10 overflow-hidden rounded-[1.125rem] border border-border/30 bg-composer shadow-[0_20px_60px_rgb(0_0_0/28%)] transition-[border-color,box-shadow] duration-200 focus-within:border-border/65 focus-within:shadow-[0_22px_70px_rgb(0_0_0/34%)]"}
      >
        <label htmlFor="cortex-question" className="sr-only">Ask Cortex about this workspace</label>
        <textarea
          ref={inputRef}
          id="cortex-question"
          value={prompt}
          onChange={(event) => onPromptChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!isSubmitting) event.currentTarget.form?.requestSubmit();
            }
          }}
          autoComplete="off"
          maxLength={MAX_ASSISTANT_QUESTION_LENGTH}
          rows={hasMessages ? 2 : 3}
          placeholder={isSubmitting ? "Draft your next question…" : hasMessages ? "Ask about a decision, source, or connection…" : "Ask about a decision, contradiction, or source"}
          className={`cortex-composer-input block w-full bg-transparent leading-6 text-foreground placeholder:text-subtle ${hasMessages ? "min-h-20 max-h-48 resize-y rounded-t-xl px-4 pb-2 pt-4 text-sm" : "min-h-28 resize-none px-5 pb-3 pt-5 text-[0.95rem]"}`}
        />
        <div className={hasMessages ? "flex items-center justify-between gap-3 px-3 pb-3" : "flex min-h-13 items-center justify-between gap-4 px-3.5 pb-3"}>
          <Link href={routes.workspace.addSource(workspaceId)} aria-label="Add source" className="inline-flex min-h-9 items-center gap-1.5 rounded-md px-2 text-xs text-subtle transition-colors hover:bg-surface/50 hover:text-foreground">
            <span aria-hidden="true" className="text-base">+</span> Add source
          </Link>
          {isSubmitting ? (
            <button type="button" onClick={onCancel} className="inline-flex min-h-9 items-center gap-2 rounded-md border border-border/30 px-3 text-xs text-muted hover:bg-surface/50">
              <span aria-hidden="true" className="size-2 rounded-[2px] bg-current" /> Stop waiting
            </button>
          ) : (
            <button type="submit" disabled={!prompt.trim()} aria-disabled={!prompt.trim()} aria-label="Send question" className={`grid size-9 shrink-0 place-items-center bg-accent text-foreground transition-colors enabled:hover:bg-accent-hover disabled:opacity-30 ${hasMessages ? "rounded-lg" : "rounded-full"}`}>
              <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" className="size-4"><path d="M10 15V5m-4 4 4-4 4 4" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </button>
          )}
        </div>
      </form>
      <div className={hasMessages ? "mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-[0.6875rem] text-subtle" : "relative mx-5 -mt-px flex min-h-10 items-center justify-between gap-4 rounded-b-xl border border-border/25 bg-surface/45 px-4 pt-px text-[0.6875rem] text-subtle"}>
        <span className="min-w-0 truncate">Workspace · {workspaceName ?? "Loading…"}</span>
        <nav aria-label="Available answer context" className="flex items-center gap-3">
          <Link href={routes.workspace.graph(workspaceId)} className="inline-flex items-center gap-1.5 hover:text-foreground">{!hasMessages ? <span className="size-1.5 rounded-full bg-accent-bright" /> : null}Graph</Link>
          <Link href={routes.workspace.sources(workspaceId)} className="inline-flex items-center gap-1.5 hover:text-foreground">{!hasMessages ? <span className="size-1.5 rounded-full bg-accent-bright" /> : null}Sources</Link>
          {hasMessages ? <span className="hidden sm:inline">Enter to send · Shift + Enter for a new line</span> : null}
        </nav>
      </div>
    </div>
  );
}
