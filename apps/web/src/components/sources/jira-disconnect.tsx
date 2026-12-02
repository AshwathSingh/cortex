"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { apiRequest } from "@/lib/api";

type Preview = { artifacts: number; edges: number };

/**
 * T-1.2 / T-1.6: the two ways to disconnect Jira.
 *
 * Keeping the data (the default) only deletes the stored token and stops
 * syncing. Removing it is destructive, so the dialog says how many artifacts and
 * edges will go (read from the server, not guessed) and asks for the site name
 * before the red button works. The server enforces both the permission and the
 * scoping; this only decides what to ask.
 */
export function JiraDisconnect({
  workspaceId,
  siteUrl,
  onCancel,
  onDisconnected,
  onError,
}: {
  workspaceId: string;
  siteUrl: string;
  onCancel: () => void;
  onDisconnected: (removedData: boolean) => void;
  onError: (error: unknown) => void;
}) {
  const [mode, setMode] = useState<"keep" | "remove">("keep");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const host = siteUrl.replace(/^https:\/\//, "");

  useEffect(() => {
    if (mode !== "remove" || preview) return;
    const controller = new AbortController();
    apiRequest<Preview>(`/api/workspaces/${workspaceId}/jira/removal-preview`, {
      signal: controller.signal,
    })
      .then(setPreview)
      .catch((error) => {
        if (!controller.signal.aborted) onError(error);
      });
    return () => controller.abort();
  }, [mode, preview, workspaceId, onError]);

  async function submit() {
    setBusy(true);
    try {
      await apiRequest<void>(
        `/api/workspaces/${workspaceId}/jira${mode === "remove" ? "?remove_data=true" : ""}`,
        { method: "DELETE" },
      );
      onDisconnected(mode === "remove");
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  const confirmed = mode === "keep" || (preview !== null && typed === host);

  return (
    <div
      role="alertdialog"
      aria-label="Disconnect Jira"
      className="mt-5 max-w-xl rounded-xl border border-border/30 p-4"
    >
      <fieldset className="grid gap-3">
        <legend className="text-sm font-medium text-foreground">
          Disconnect Jira
        </legend>
        <label className="flex items-start gap-2 text-sm text-foreground">
          <input
            type="radio"
            name="jira-disconnect"
            checked={mode === "keep"}
            onChange={() => setMode("keep")}
          />
          <span>
            Keep Jira data
            <span className="block text-muted">
              The stored API token is deleted and syncing stops. Issues already
              ingested and their relationships stay in the graph.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-2 text-sm text-foreground">
          <input
            type="radio"
            name="jira-disconnect"
            checked={mode === "remove"}
            onChange={() => setMode("remove")}
          />
          <span>
            Remove all Jira data
            <span className="block text-muted">
              Also deletes every Jira artifact and every relationship attached
              to one, including manual and suggested ones.
            </span>
          </span>
        </label>
      </fieldset>

      {mode === "remove" ? (
        <div className="mt-4 grid gap-3">
          <p role="status" className="text-sm text-foreground">
            {preview
              ? `This permanently removes ${preview.artifacts.toLocaleString()} artifact${preview.artifacts === 1 ? "" : "s"} and ${preview.edges.toLocaleString()} relationship${preview.edges === 1 ? "" : "s"}.`
              : "Counting what would be removed…"}
          </p>
          <FormField
            id="jira-confirm-site"
            label={`Type ${host} to confirm`}
            autoComplete="off"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
      ) : null}

      <div className="mt-4 flex gap-3">
        <Button
          type="button"
          size="small"
          variant={mode === "remove" ? "danger" : "outline"}
          disabled={busy || !confirmed}
          onClick={submit}
        >
          {mode === "remove" ? "Remove all" : "Disconnect and keep data"}
        </Button>
        <Button type="button" size="small" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
