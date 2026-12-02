"use client";

import { useEffect, useRef, useState } from "react";

import { ApiError } from "@/lib/api";
import {
  askAssistant,
  type AssistantHistoryMessage,
} from "@/lib/assistant-client";

import { AssistantComposer } from "./assistant-composer";
import {
  type AssistantTurn,
  type AssistantTurnHandle,
  useAssistantConversations,
} from "./assistant-conversation-context";
import { AssistantConversationTurn } from "./assistant-conversation-turn";
import { useWorkspace } from "./workspace-context";

const EMPTY_TURNS: AssistantTurn[] = [];

const promptSuggestions = [
  "Why was this architecture chosen?",
  "Show open contradictions",
  "Summarize recent decisions",
];

const headingVariants = [
  ["What should we explore in", "?"],
  ["What would you like to understand about", "?"],
  ["What should Cortex investigate in", "?"],
  ["Where should we begin in", "?"],
  ["What needs a closer look in", "?"],
  ["What question should we answer about", "?"],
  ["What should we trace through", "?"],
] as const;

function chooseHeadingVariant(workspaceId: string) {
  const storageKey = `cortex:home-heading:${workspaceId}`;
  let previousVariant: number | null = null;

  try {
    const storedValue = window.sessionStorage.getItem(storageKey);
    const storedVariant = storedValue === null ? Number.NaN : Number(storedValue);
    if (
      Number.isInteger(storedVariant) &&
      storedVariant >= 0 &&
      storedVariant < headingVariants.length
    ) {
      previousVariant = storedVariant;
    }
  } catch {
    // Browser storage is optional; the heading can still vary without it.
  }

  const availableVariants =
    previousVariant === null ? headingVariants.length : headingVariants.length - 1;
  const randomOffset = Math.floor(Math.random() * availableVariants);
  const nextVariant =
    previousVariant === null
      ? randomOffset
      : (previousVariant + 1 + randomOffset) % headingVariants.length;

  try {
    window.sessionStorage.setItem(storageKey, String(nextVariant));
  } catch {
    // Ignore unavailable browser storage.
  }
  return nextVariant;
}

function historyFromTurns(turns: AssistantTurn[]): AssistantHistoryMessage[] {
  return turns
    .filter((turn) => turn.status === "complete")
    .flatMap((turn) => [
      { role: "user" as const, content: turn.question },
      { role: "assistant" as const, content: turn.answer },
    ])
    .slice(-20);
}

function requestErrorMessage(error: unknown) {
  if (error instanceof DOMException && error.name === "AbortError") {
    return "This response was cancelled.";
  }
  if (error instanceof ApiError || error instanceof Error) {
    return error.message;
  }
  return "The assistant could not answer this question. Please try again.";
}

export function WorkspaceDetail({ workspaceId }: { workspaceId: string }) {
  const { user, workspace } = useWorkspace();
  const {
    activeConversation,
    draft: prompt,
    setDraft: setPrompt,
    beginTurn,
    completeTurn,
    failTurn,
    retryTurn,
    cancelTurn,
    startNewConversation: beginNewConversation,
  } = useAssistantConversations();
  const promptInput = useRef<HTMLTextAreaElement>(null);
  const conversationHistory = useRef<HTMLDivElement>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const previousWorkspaceId = useRef(workspaceId);
  const previousConversationId = useRef<string | null>(null);
  const scrollState = useRef({ conversationId: "", turns: 0 });
  const activeHandle = useRef<AssistantTurnHandle | null>(null);
  const [headingVariantIndex, setHeadingVariantIndex] = useState(0);
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const turns = activeConversation?.turns ?? EMPTY_TURNS;

  useEffect(() => {
    const timer = window.setTimeout(() => setHeadingVariantIndex(chooseHeadingVariant(workspaceId)), 0);
    return () => window.clearTimeout(timer);
  }, [workspaceId]);

  useEffect(() => {
    if (previousWorkspaceId.current !== workspaceId) {
      previousWorkspaceId.current = workspaceId;
      promptInput.current?.focus();
    }
    return () => {
      activeRequest.current?.abort();
      if (activeHandle.current) cancelTurn(activeHandle.current);
      activeRequest.current = null;
      activeHandle.current = null;
    };
  }, [workspaceId, cancelTurn]);

  useEffect(() => {
    const history = conversationHistory.current;
    const conversationId = activeConversation?.id ?? "";
    const previous = scrollState.current;
    if (history && (previous.conversationId !== conversationId || turns.length > previous.turns
      || history.scrollHeight - history.scrollTop - history.clientHeight < 120)) {
      history.scrollTop = history.scrollHeight;
    }
    scrollState.current = { conversationId, turns: turns.length };
  }, [activeConversation?.id, turns]);

  useEffect(() => {
    if (previousConversationId.current && !activeConversation) {
      promptInput.current?.focus();
    }
    previousConversationId.current = activeConversation?.id ?? null;
  }, [activeConversation]);

  function selectSuggestion(suggestion: string) {
    setPrompt(suggestion);
    promptInput.current?.focus();
  }

  function cancelResponse() {
    activeRequest.current?.abort();
    if (activeHandle.current) cancelTurn(activeHandle.current);
    activeRequest.current = null;
    activeHandle.current = null;
    setIsSubmitting(false);
    promptInput.current?.focus();
  }

  function startNewConversation() {
    cancelResponse();
    beginNewConversation();
    setCopiedTurnId(null);
  }

  async function copyAnswer(turn: AssistantTurn) {
    try {
      await navigator.clipboard.writeText(turn.answer);
      setCopiedTurnId(turn.id);
    } catch {
      setCopiedTurnId(null);
    }
  }

  async function sendQuestion(
    question: string,
    existingHandle?: AssistantTurnHandle,
  ) {
    if (activeRequest.current) return;
    const normalizedQuestion = question.trim();
    if (!normalizedQuestion) return;

    const handle = existingHandle ?? beginTurn(normalizedQuestion);
    if (existingHandle) retryTurn(existingHandle);
    else setPrompt("");

    const controller = new AbortController();
    activeRequest.current = controller;
    activeHandle.current = handle;
    setIsSubmitting(true);
    try {
      const response = await askAssistant({
        workspaceId,
        question: normalizedQuestion,
        history: historyFromTurns(turns),
        signal: controller.signal,
      });
      if (!controller.signal.aborted) completeTurn(handle, response);
    } catch (error) {
      if (!controller.signal.aborted) failTurn(handle, requestErrorMessage(error));
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        activeHandle.current = null;
        setIsSubmitting(false);
        window.setTimeout(() => promptInput.current?.focus(), 0);
      }
    }
  }

  function retryQuestion(turn: AssistantTurn) {
    if (!activeConversation) return;
    void sendQuestion(turn.question, {
      conversationId: activeConversation.id,
      turnId: turn.id,
    });
  }

  const [headingPrefix, headingSuffix] = headingVariants[headingVariantIndex];
  const hasMessages = turns.length > 0;
  const userLabel = user?.display_name?.trim() || user?.email || "You";
  const conversationTitle = activeConversation?.title ?? "Chat";

  return (
    <main className="flex h-[calc(100dvh-var(--cortex-mobile-header-height))] min-h-[30rem] flex-col overflow-hidden lg:h-dvh">
      {hasMessages ? <header className="flex min-h-16 shrink-0 items-center justify-between gap-3 border-b border-border/20 px-[var(--cortex-page-gutter)] py-3">
        <div className="min-w-0">
          <p className="text-xs text-subtle">{workspace?.name ?? "Workspace"}</p>
          <h1 id="assistant-session-heading" title={conversationTitle} className="mt-1 truncate text-sm font-medium text-foreground">{conversationTitle}</h1>
        </div>
        <button type="button" onClick={startNewConversation} disabled={!hasMessages && !isSubmitting} className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs text-muted hover:bg-surface/40 hover:text-foreground disabled:opacity-40">
          <span aria-hidden="true">+</span> New conversation
        </button>
      </header> : null}
      <div className={`mx-auto flex min-h-0 w-full flex-1 flex-col px-[var(--cortex-page-gutter)] ${hasMessages ? "max-w-[66rem]" : "max-w-[76rem] pb-8 pt-6"}`}>
        <section aria-labelledby={hasMessages ? "assistant-session-heading" : "ask-cortex-heading"} className={`mx-auto flex min-h-0 w-full flex-1 flex-col ${hasMessages ? "max-w-[48rem]" : "max-w-[51rem] justify-center pb-24"}`}>
          <div ref={conversationHistory} aria-label={hasMessages ? "Conversation history" : undefined} className={hasMessages ? "min-h-0 flex-1 overflow-y-auto py-6" : "shrink-0"}>
            {hasMessages ? (
              <ol className="space-y-8">
                {turns.map((turn, turnIndex) => (
                  <li key={turn.id}>
                    <AssistantConversationTurn
                      turn={turn}
                      turnIndex={turnIndex}
                      workspaceId={workspaceId}
                      userLabel={userLabel}
                      isCopied={copiedTurnId === turn.id}
                      isLatest={turnIndex === turns.length - 1}
                      onCopy={() => void copyAnswer(turn)}
                      onRetry={() => retryQuestion(turn)}
                      onSelectSuggestion={selectSuggestion}
                      onFocusComposer={() => promptInput.current?.focus()}
                    />
                  </li>
                ))}
              </ol>
            ) : (
              <>
                <h1 id="ask-cortex-heading" className="text-center text-[clamp(1.65rem,3vw,2.25rem)] font-medium leading-tight tracking-[-0.035em] text-foreground">
                  {headingPrefix}{" "}
                  <span className="decoration-border decoration-dotted underline underline-offset-4">{workspace?.name ?? "this workspace"}</span>
                  {headingSuffix}
                </h1>
                <p className="mx-auto mt-3 max-w-[38rem] text-center text-sm leading-6 text-subtle">Trace project decisions, surface contradictions, and connect answers to workspace evidence.</p>
              </>
            )}
          </div>
          <AssistantComposer
            inputRef={promptInput}
            workspaceId={workspaceId}
            workspaceName={workspace?.name ?? null}
            prompt={prompt}
            hasMessages={hasMessages}
            isSubmitting={isSubmitting}
            onPromptChange={setPrompt}
            onSubmit={() => void sendQuestion(prompt)}
            onCancel={cancelResponse}
          />
          {!hasMessages ? (
            <section aria-labelledby="prompt-suggestions" className="mt-6">
              <h2 id="prompt-suggestions" className="sr-only">Try asking</h2>
              <div className="flex flex-wrap items-center justify-center gap-1 text-xs text-subtle">
                {promptSuggestions.map((suggestion) => (
                  <button key={suggestion} type="button" onClick={() => selectSuggestion(suggestion)} className="min-h-8 rounded-lg px-3 transition-colors hover:bg-surface/45 hover:text-muted">{suggestion}</button>
                ))}
              </div>
            </section>
          ) : null}
        </section>
      </div>
    </main>
  );
}
