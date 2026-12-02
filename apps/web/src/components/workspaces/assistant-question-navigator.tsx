"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

type Question = { id: string; question: string };

export function AssistantQuestionNavigator({ questions, onSelect }: {
  questions: readonly Question[];
  onSelect: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ top: 0, left: 0 });
  const [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const dialogId = useId();
  const headingId = useId();
  const resultsId = useId();
  const searchable = questions.length > 5;
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const matches = questions.map((question, index) => ({ ...question, number: index + 1 }))
    .filter(({ question, number }) => terms.every((term) => `${number} ${question}`.toLocaleLowerCase().includes(term)));

  useEffect(() => {
    if (!open) return;
    if (searchable) search.current?.focus();
    else root.current?.querySelector<HTMLButtonElement>("[data-question]")?.focus();
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    const close = () => setOpen(false);
    window.addEventListener("resize", close);
    return () => { document.removeEventListener("pointerdown", dismiss); window.removeEventListener("resize", close); };
  }, [open, searchable]);

  function handleKeys(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
      return;
    }
    const buttons = Array.from(root.current?.querySelectorAll<HTMLButtonElement>("[data-question]") ?? []);
    if (!buttons.length) return;
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    let next: number | undefined;
    if (event.key === "ArrowDown") next = (index + 1) % buttons.length;
    if (event.key === "ArrowUp") next = index <= 0 ? buttons.length - 1 : index - 1;
    if (index >= 0 && event.key === "Home") next = 0;
    if (index >= 0 && event.key === "End") next = buttons.length - 1;
    if (next !== undefined) {
      event.preventDefault();
      buttons[next].focus();
      buttons[next].scrollIntoView?.({ block: "nearest" });
    }
  }

  return (
    <div ref={root} className="relative" onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }}>
      <button ref={trigger} type="button" aria-label={`Jump to question (${questions.length})`}
        aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? dialogId : undefined}
        onClick={() => {
          const rect = trigger.current?.getBoundingClientRect();
          const width = Math.min(352, window.innerWidth - 32);
          if (rect) setPosition({ top: rect.bottom + 8, left: Math.max(16, Math.min(window.innerWidth - width - 16, rect.right - width)) });
          setQuery(""); setOpen(!open);
        }}
        className={`inline-flex min-h-11 items-center gap-2 rounded-md px-2 text-xs transition-colors hover:bg-surface/60 hover:text-foreground focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 ${open ? "bg-surface/60 text-foreground" : "text-muted"}`}>
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5.5 4h7M5.5 8h7M5.5 12h7M2.5 4h.01M2.5 8h.01M2.5 12h.01" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></svg>
        <span className="hidden sm:inline">Questions</span>
        <span className="tabular-nums text-subtle">{questions.length}</span>
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true" className={open ? "rotate-180" : ""}><path d="m3 4.5 3 3 3-3" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
      </button>
      {open ? <div id={dialogId} role="dialog" aria-labelledby={headingId} onKeyDown={handleKeys}
        style={position} className="fixed z-40 w-[22rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border/60 bg-background shadow-2xl shadow-black/30">
        <div className="border-b border-border/30 px-3 py-3">
          <h2 id={headingId} className="text-xs font-medium text-foreground">Questions in this conversation</h2>
          {searchable ? <input ref={search} type="search" aria-label="Find a question" aria-controls={resultsId} placeholder="Find a question…" value={query} onChange={(event) => setQuery(event.target.value)}
            className="mt-2 w-full rounded-md border border-border/40 bg-surface/30 px-2.5 py-2 text-sm text-foreground placeholder:text-subtle focus:outline-2 focus:outline-accent-bright" /> : null}
        </div>
        <nav id={resultsId} aria-label="Conversation questions" className="max-h-[min(22rem,50dvh)] overflow-y-auto overscroll-contain p-1.5">
          {matches.length ? <ol>{matches.map(({ id, question, number }) => <li key={id}>
            <button data-question type="button" onClick={() => { setOpen(false); onSelect(id); }}
              className="flex w-full items-start gap-3 rounded-md px-2.5 py-2.5 text-left text-sm text-muted hover:bg-surface/70 hover:text-foreground focus:bg-surface/70 focus:text-foreground focus:outline-2 focus:outline-accent-bright focus:-outline-offset-2">
              <span aria-hidden="true" className="mt-0.5 w-5 shrink-0 text-right text-xs tabular-nums text-subtle">{number}</span>
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">{question}</span>
            </button>
          </li>)}</ol> : <p role="status" className="px-3 py-6 text-center text-sm text-muted">No matching questions</p>}
        </nav>
        <div className="flex items-center justify-between border-t border-border/30 px-3 py-2 text-[11px] text-subtle">
          <span>{matches.length} of {questions.length} questions</span><span aria-hidden="true">↑ ↓ Navigate · Esc Close</span>
        </div>
      </div> : null}
    </div>
  );
}
