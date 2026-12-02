"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { FeedbackAlert } from "@/components/ui/feedback-alert";
import { FormField } from "@/components/ui/form-field";
import { ApiError, apiRequest } from "@/lib/api";
import type { JiraConnection } from "@/lib/api-types";
import { useSourceOptions } from "@/lib/use-source-options";

/**
 * T-1.2: connecting a Jira Cloud site with an email and API token.
 *
 * The token is write-only: the server validates it against Jira before storing
 * it and only ever sends back a mask, so a connected row shows "••••" and the
 * form never pre-fills it. Disconnecting deletes the stored credential and
 * stops syncing; already-ingested Jira items stay in the graph.
 */
export function JiraConnect({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const { state: options } = useSourceOptions(workspaceId);
  const [connection, setConnection] = useState<JiraConnection | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [siteUrl, setSiteUrl] = useState("");
  const [email, setEmail] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  const fail = useCallback(
    (requestError: unknown, fallback: string) => {
      if (requestError instanceof ApiError && requestError.status === 401) {
        router.replace("/login");
        return;
      }
      setError(requestError instanceof ApiError ? requestError.message : fallback);
    },
    [router],
  );

  useEffect(() => {
    const controller = new AbortController();
    apiRequest<JiraConnection | null>(`/api/workspaces/${workspaceId}/jira`, {
      signal: controller.signal,
    })
      .then((data) => {
        setConnection(data);
        setLoaded(true);
      })
      .catch((requestError) => {
        if (!controller.signal.aborted)
          fail(requestError, "Unable to load the Jira connection.");
      });
    return () => controller.abort();
  }, [workspaceId, fail]);

  const availability =
    options.kind === "ready"
      ? options.data.providers.find((item) => item.kind === "jira")
      : null;
  const active = connection && connection.status !== "disconnected";

  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await apiRequest<JiraConnection>(
        `/api/workspaces/${workspaceId}/jira`,
        {
          method: "PUT",
          body: JSON.stringify({
            site_url: siteUrl,
            email,
            api_token: apiToken,
          }),
        },
      );
      setConnection(saved);
      setApiToken("");
    } catch (requestError) {
      fail(requestError, "Could not reach the Cortex server.");
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    setError(null);
    try {
      await apiRequest<void>(`/api/workspaces/${workspaceId}/jira`, {
        method: "DELETE",
      });
      setConnection((current) =>
        current ? { ...current, status: "disconnected", api_token: null } : null,
      );
      setConfirming(false);
    } catch (requestError) {
      fail(requestError, "Could not disconnect Jira.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      id="jira"
      tabIndex={-1}
      aria-labelledby="jira-heading"
      className="mt-12 scroll-mt-8"
    >
      <div className="border-b border-border/30 pb-4">
        <h2 id="jira-heading" className="text-base font-semibold text-foreground">
          Jira
        </h2>
        <p className="mt-1 text-sm text-muted">
          Index Jira Cloud issues and their statuses.
        </p>
      </div>
      <FeedbackAlert message={error} />

      {!loaded ? (
        <p role="status" className="mt-6 text-sm text-muted">
          Loading Jira connection…
        </p>
      ) : active ? (
        <div className="mt-5">
          <dl className="grid max-w-xl gap-2 text-sm">
            <div className="flex gap-3">
              <dt className="w-24 text-muted">Site</dt>
              <dd className="text-foreground">{connection.site_url}</dd>
            </div>
            <div className="flex gap-3">
              <dt className="w-24 text-muted">Email</dt>
              <dd className="text-foreground">{connection.email}</dd>
            </div>
            <div className="flex gap-3">
              <dt className="w-24 text-muted">API token</dt>
              <dd className="text-foreground">{connection.api_token}</dd>
            </div>
            <div className="flex gap-3">
              <dt className="w-24 text-muted">Status</dt>
              <dd className="text-foreground">{connection.status}</dd>
            </div>
          </dl>
          {confirming ? (
            <div role="alertdialog" aria-label="Disconnect Jira" className="mt-5 max-w-xl rounded-xl border border-border/30 p-4">
              <p className="text-sm text-foreground">
                Disconnect Jira? The stored API token is deleted and syncing
                stops. Issues already ingested stay in the graph.
              </p>
              <div className="mt-3 flex gap-3">
                <Button type="button" size="small" disabled={busy} onClick={disconnect}>
                  Disconnect and keep data
                </Button>
                <Button type="button" size="small" disabled={busy} onClick={() => setConfirming(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button type="button" size="small" className="mt-5" onClick={() => setConfirming(true)}>
              Disconnect
            </Button>
          )}
        </div>
      ) : availability && !availability.available ? (
        <p className="mt-5 text-sm text-muted">{availability.reason}</p>
      ) : (
        <form onSubmit={connect} className="mt-5 grid max-w-xl gap-4">
          {connection ? (
            <p className="text-sm text-muted">
              Jira is disconnected. Reconnect {connection.site_url} to resume;
              already-ingested issues are re-linked, not duplicated.
            </p>
          ) : null}
          <FormField id="jira-site" label="Site URL" placeholder="acme.atlassian.net" value={siteUrl} onChange={(e) => setSiteUrl(e.target.value)} required />
          <FormField id="jira-email" label="Atlassian email" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} required />
          <FormField id="jira-token" label="API token" type="password" autoComplete="off" hint="Create one in your Atlassian account security settings" value={apiToken} onChange={(e) => setApiToken(e.target.value)} required />
          <div>
            <Button type="submit" disabled={busy}>
              {busy ? "Checking…" : "Connect Jira"}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
