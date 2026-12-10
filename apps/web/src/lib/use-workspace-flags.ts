"use client";

import { useCallback, useEffect, useState } from "react";

import { subscribeSourceRemovals } from "@/lib/workspace-data-events";
import { ApiError, apiRequest } from "@/lib/api";
import type { WorkspaceFlags } from "@/lib/api-types";

/**
 * T-28.2: the Pruning Agent's findings for a workspace.
 *
 * Fetched on mount and on demand, never polled. The rules run on the read, so
 * every fetch is a fresh run over the whole workspace -- cheap enough to ask for
 * when the reader wants it, too heavy to repeat on a timer behind their back.
 */

type State =
  | { kind: "loading" }
  | { kind: "ready"; data: WorkspaceFlags }
  //: `status` is carried so the caller can act on 401 without matching on the
  //: message text, which is the server's wording and not a contract.
  | { kind: "error"; message: string; status: number | null };

export function useWorkspaceFlags(workspaceId: string) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [request, setRequest] = useState({ version: 0, sendEmails: false });
  const [isChecking, setIsChecking] = useState(true);

  const refresh = useCallback(() => {
    setIsChecking(true);
    setRequest((current) => ({ version: current.version + 1, sendEmails: false }));
  }, []);
  const checkAgain = useCallback(() => {
    setIsChecking(true);
    setRequest((current) => ({ version: current.version + 1, sendEmails: true }));
  }, []);
  useEffect(() => subscribeSourceRemovals(workspaceId, refresh), [workspaceId, refresh]);

  useEffect(() => {
    const controller = new AbortController();

    async function load() {
      try {
        const data = await apiRequest<WorkspaceFlags>(
          `/api/workspaces/${workspaceId}/flags${request.sendEmails ? "?resend_notifications=true" : ""}`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) setState({ kind: "ready", data });
      } catch (requestError) {
        if (controller.signal.aborted) return;
        setState({
          kind: "error",
          message:
            requestError instanceof ApiError
              ? requestError.message
              : "Unable to check this workspace for review items.",
          status: requestError instanceof ApiError ? requestError.status : null,
        });
      } finally {
        if (!controller.signal.aborted) setIsChecking(false);
      }
    }

    void load();
    return () => controller.abort();
  }, [request, workspaceId]);

  return { state, refresh, checkAgain, isChecking };
}
