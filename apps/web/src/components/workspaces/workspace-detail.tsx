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
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const turns = activeConversation?.turns ?? EMPTY_TURNS;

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

  const hasMessages = turns.length > 0;
  const userLabel = user?.display_name?.trim() || user?.email || "You";
  const conversationTitle = activeConversation?.title ?? "Chat";

  return (
    <main className="flex h-[calc(100dvh-var(--cortex-mobile-header-height))] min-h-[30rem] flex-col overflow-hidden lg:h-dvh">
      <header className="flex min-h-16 shrink-0 items-center justify-between gap-3 border-b border-border/20 px-[var(--cortex-page-gutter)] py-3">
        <div className="min-w-0">
          <p className="text-xs text-subtle">{workspace?.name ?? "Workspace"}</p>
          <h1 id="assistant-session-heading" title={conversationTitle} className="mt-1 truncate text-sm font-medium text-foreground">{conversationTitle}</h1>
        </div>
        <button type="button" onClick={startNewConversation} disabled={!hasMessages && !isSubmitting} className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs text-muted hover:bg-surface/40 hover:text-foreground disabled:opacity-40">
          <span aria-hidden="true">+</span> New conversation
        </button>
      </header>
      <div className="mx-auto flex min-h-0 w-full max-w-[66rem] flex-1 flex-col px-[var(--cortex-page-gutter)]">
        <section aria-labelledby="assistant-session-heading" className="mx-auto flex min-h-0 w-full max-w-[48rem] flex-1 flex-col">
          <div ref={conversationHistory} aria-label="Conversation history" className="min-h-0 flex-1 overflow-y-auto py-6">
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
              <div className="flex min-h-full flex-col justify-center py-6">
                <h2 className="text-xl font-medium tracking-[-0.025em] text-foreground">Ask about your workspace</h2>
                <p className="mt-2 max-w-lg text-sm leading-6 text-subtle">Trace project decisions and find the indexed evidence behind them.</p>
                <section aria-labelledby="prompt-suggestions" className="mt-6 max-w-lg">
                  <h3 id="prompt-suggestions" className="mb-2 text-xs text-subtle">Start with a question</h3>
                  <div className="divide-y divide-border/15">
                    {promptSuggestions.map((suggestion) => (
                      <button key={suggestion} type="button" onClick={() => selectSuggestion(suggestion)} className="flex min-h-11 w-full items-center justify-between gap-3 py-2 text-left text-sm text-muted hover:text-foreground">
                        {suggestion}<span aria-hidden="true" className="text-subtle">↗</span>
                      </button>
                    ))}
                  </div>
                </section>
              </div>
            )}
          </div>
          <AssistantComposer
            inputRef={promptInput}
            workspaceId={workspaceId}
            workspaceName={workspace?.name ?? null}
            prompt={prompt}
            isSubmitting={isSubmitting}
            onPromptChange={setPrompt}
            onSubmit={() => void sendQuestion(prompt)}
            onCancel={cancelResponse}
          />
        </section>
      </div>
    </main>
  );
}
