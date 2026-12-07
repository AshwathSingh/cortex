"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

export function FilterSelect<T extends string>({ label, value, options, onChange, onClear }: {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
  onClear?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ top: 0, left: 0 });
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const typed = useRef({ text: "", time: 0 });
  const id = useId();
  const selected = options.findIndex((option) => option.value === value);
  const current = options[selected];

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    const close = () => setOpen(false);
    const closeOnOutsideScroll = (event: Event) => {
      if (!(event.target instanceof Node) || !root.current?.contains(event.target)) setOpen(false);
    };
    window.addEventListener("resize", close);
    window.addEventListener("scroll", closeOnOutsideScroll, true);
    return () => { document.removeEventListener("pointerdown", dismiss); window.removeEventListener("resize", close); window.removeEventListener("scroll", closeOnOutsideScroll, true); };
  }, [open]);

  useEffect(() => {
    if (open) document.getElementById(`${id}-${active}`)?.scrollIntoView?.({ block: "nearest" });
  }, [active, open, id]);

  function show() {
    const rect = trigger.current?.getBoundingClientRect();
    if (rect) {
      const height = Math.min(options.length * 44 + 44, window.innerHeight - 32);
      const top = rect.bottom + height + 6 > window.innerHeight - 16 && rect.top > height + 16
        ? rect.top - height - 6 : rect.bottom + 6;
      setPosition({ top, left: Math.max(16, Math.min(rect.left, window.innerWidth - 192)) });
    }
    setOpen(true);
  }

  function choose(index: number) {
    if (options[index]) onChange(options[index].value);
    setOpen(false);
    trigger.current?.focus();
  }

  function handleKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      return;
    }
    if (open && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      choose(active);
      return;
    }
    let next: number | undefined;
    if (event.key === "ArrowDown") next = open ? (active + 1) % options.length : Math.max(0, selected);
    if (event.key === "ArrowUp") next = open ? (active - 1 + options.length) % options.length : Math.max(0, selected);
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = options.length - 1;
    if (event.key.length === 1 && event.key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const now = Date.now();
      const char = event.key.toLocaleLowerCase();
      const previous = now - typed.current.time < 700 ? typed.current.text : "";
      const text = previous === char ? char : previous + char;
      typed.current = { text, time: now };
      const found = options.findIndex((option) => option.label.toLocaleLowerCase().startsWith(text));
      if (found >= 0) next = found;
    }
    if (next !== undefined && options.length) {
      event.preventDefault();
      setActive(next);
      show();
    }
  }

  return <div ref={root} className={`relative inline-flex items-center rounded-md ${onClear ? "bg-surface/50 ring-1 ring-border/50" : ""}`} onBlur={(event) => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    <button ref={trigger} type="button" role="combobox" aria-label={`${label}: ${current?.label ?? value}`}
      aria-haspopup="listbox" aria-expanded={open} aria-controls={id}
      aria-activedescendant={open ? `${id}-${active}` : undefined}
      onKeyDown={handleKey} onClick={() => { setActive(Math.max(0, selected)); typed.current = { text: "", time: 0 }; if (open) setOpen(false); else show(); }}
      className={`inline-flex min-h-11 items-center gap-2 rounded-md px-2 text-xs transition-colors hover:bg-surface/50 hover:text-foreground focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 ${open || onClear ? "text-foreground" : "text-muted"}`}>
      {current?.label ?? value}
      <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true" className={`text-subtle ${open ? "rotate-180" : ""}`}><path d="m3 4.5 3 3 3-3" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
    </button>
    {onClear ? <button type="button" aria-label={`Clear ${label.toLocaleLowerCase()} filter`}
      onClick={() => { setOpen(false); onClear(); trigger.current?.focus(); }}
      className="min-h-11 min-w-9 rounded-r-md text-sm text-subtle hover:bg-surface/60 hover:text-foreground focus-visible:outline-2 focus-visible:outline-accent-bright sm:min-h-9 sm:min-w-7">
      <span aria-hidden="true">×</span>
    </button> : null}
    {open ? <div id={id} role="listbox" aria-label={label}
      style={{ ...position, maxHeight: `calc(100dvh - ${position.top + 16}px)` }} className="fixed z-40 w-44 max-w-[calc(100vw-2rem)] overflow-y-auto overscroll-contain rounded-lg border border-border/60 bg-background p-1 shadow-xl shadow-black/30">
      <p aria-hidden="true" className="px-2.5 pb-1.5 pt-2 text-[11px] text-subtle">{label}</p>
      {options.map((option, index) => <button key={option.value} type="button" id={`${id}-${index}`} role="option" aria-selected={value === option.value} tabIndex={-1}
        onPointerDown={(event) => event.preventDefault()} onPointerMove={() => setActive(index)} onClick={() => choose(index)}
        className={`flex min-h-10 w-full items-center justify-between gap-5 rounded-md px-2.5 py-2 text-left text-xs sm:min-h-9 ${active === index ? "bg-surface/70 text-foreground" : "text-muted"}`}>
        <span>{option.label}</span>
        <span className="w-3 text-accent-bright" aria-hidden="true">{value === option.value ? "✓" : ""}</span>
      </button>)}
    </div> : null}
  </div>;
}
