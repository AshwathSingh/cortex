"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { FeedbackAlert } from "@/components/ui/feedback-alert";
import { FormField } from "@/components/ui/form-field";
import { JiraDisconnect } from "@/components/sources/jira-disconnect";
import { ApiError, apiRequest } from "@/lib/api";
import type {
  JiraConnection,
  JiraImportResult,
  JiraProject,
} from "@/lib/api-types";
import { useSourceOptions } from "@/lib/use-source-options";

/**
 * T-1.2: connecting a Jira Cloud site with an email and API token.
 *
 * The token is write-only: the server validates it against Jira before storing
 * it and only ever sends back a mask, so a connected row shows "••••" and the
 * form never pre-fills it. Disconnecting deletes the stored credential and
 * stops syncing; already-ingested Jira items stay in the graph.
 */
const STATUS_NOTES: Record<string, string> = {
  rate_limited:
    "Jira is rate limiting Cortex. Syncing resumes automatically; nothing is lost.",
  error:
    "The last sync failed. It retries automatically, or use Sync now to retry immediately.",
};

export function JiraConnect({
  workspaceId,
  onIngested,
}: {
  workspaceId: string;
  /** Called after a successful import so the source list refreshes. */
  onIngested?: () => void;
}) {
  const router = useRouter();
  const { state: options } = useSourceOptions(workspaceId);
  const [connection, setConnection] = useState<JiraConnection | null>(null);
  const [loaded, setLoaded] = useState(false);
  // null until typed: the form then falls back to the stored connection, so
  // reconnecting after a dead token only asks for a new token.
  const [siteUrl, setSiteUrl] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const [apiToken, setApiToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [projects, setProjects] = useState<JiraProject[] | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [result, setResult] = useState<string | null>(null);

  const fail = useCallback(
    (requestError: unknown, fallback: string) => {
      if (requestError instanceof ApiError && requestError.status === 401) {
        router.replace("/login");
        return;
      }
      setError(
        requestError instanceof ApiError ? requestError.message : fallback,
      );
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

  const siteValue = siteUrl ?? connection?.site_url ?? "";
  const emailValue = email ?? connection?.email ?? "";
  const availability =
    options.kind === "ready"
      ? options.data.providers.find((item) => item.kind === "jira")
      : null;
  // A dead token (auth_error) also shows the form: syncing is paused until a new
  // one is entered, and the same site keeps its projects and cursor.
  const active =
    connection &&
    connection.status !== "disconnected" &&
    connection.status !== "auth_error";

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
            site_url: siteValue,
            email: emailValue,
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

  async function openProjects() {
    if (!connection) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setProjects(
        await apiRequest<JiraProject[]>(
          `/api/workspaces/${workspaceId}/jira/projects`,
        ),
      );
      setChosen(new Set(connection.selected_project_keys));
    } catch (requestError) {
      fail(requestError, "Unable to list Jira projects.");
    } finally {
      setBusy(false);
    }
  }

  async function saveProjects() {
    setBusy(true);
    setError(null);
    try {
      setConnection(
        await apiRequest<JiraConnection>(
          `/api/workspaces/${workspaceId}/jira/projects`,
          {
            method: "PUT",
            body: JSON.stringify({ project_keys: [...chosen] }),
          },
        ),
      );
      setProjects(null);
    } catch (requestError) {
      fail(requestError, "Could not save the project selection.");
    } finally {
      setBusy(false);
    }
  }

  async function importIssues() {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const done = await apiRequest<JiraImportResult>("/api/ingest/jira", {
        method: "POST",
        body: JSON.stringify({ workspace_id: workspaceId }),
      });
      setResult(
        `Synced ${done.issues.toLocaleString()} issue${done.issues === 1 ? "" : "s"} from ${done.site}.`,
      );
      // The server stamped the sync time; read it back for the row above.
      setConnection(
        await apiRequest<JiraConnection | null>(
          `/api/workspaces/${workspaceId}/jira`,
        ),
      );
      onIngested?.();
    } catch (requestError) {
      fail(
        requestError,
        "Could not import from Jira. The Cortex server is unreachable.",
      );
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
        <h2
          id="jira-heading"
          className="text-base font-semibold text-foreground"
        >
          Jira
        </h2>
        <p className="mt-1 text-sm text-muted">
          Index Jira Cloud issues and their statuses.
        </p>
      </div>
      <FeedbackAlert message={error} />
      {result ? (
        <p role="status" className="mt-4 text-sm text-foreground">
          {result}
        </p>
      ) : null}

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
            <div className="flex gap-3">
              <dt className="w-24 text-muted">Last synced</dt>
              <dd className="text-foreground">
                {connection.last_synced_at
                  ? new Date(connection.last_synced_at).toLocaleString()
                  : "Never"}
              </dd>
            </div>
            <div className="flex gap-3">
              <dt className="w-24 text-muted">Projects</dt>
              <dd className="text-foreground">
                {connection.selected_project_keys.length
                  ? connection.selected_project_keys.join(", ")
                  : "None selected"}
              </dd>
            </div>
          </dl>
          {STATUS_NOTES[connection.status] ? (
            <p role="status" className="mt-4 text-sm text-muted">
              {STATUS_NOTES[connection.status]}
            </p>
          ) : null}
          {projects ? (
            <fieldset className="mt-5 max-w-xl">
              <legend className="text-sm font-medium text-foreground">
                Projects to import
              </legend>
              {projects.length === 0 ? (
                <p className="mt-2 text-sm text-muted">
                  This token cannot see any projects.
                </p>
              ) : (
                <ul className="mt-2 grid gap-2">
                  {projects.map((project) => (
                    <li key={project.key}>
                      <label className="flex items-center gap-2 text-sm text-foreground">
                        <input
                          type="checkbox"
                          checked={chosen.has(project.key)}
                          onChange={() =>
                            setChosen((current) => {
                              const next = new Set(current);
                              if (!next.delete(project.key))
                                next.add(project.key);
                              return next;
                            })
                          }
                        />
                        {project.name} ({project.key})
                      </label>
                    </li>
                  ))}
                </ul>
              )}
              <div className="mt-3 flex gap-3">
                <Button
                  type="button"
                  size="small"
                  disabled={busy || chosen.size === 0}
                  onClick={saveProjects}
                >
                  Save projects
                </Button>
                <Button
                  type="button"
                  size="small"
                  disabled={busy}
                  onClick={() => setProjects(null)}
                >
                  Cancel
                </Button>
              </div>
            </fieldset>
          ) : (
            <div className="mt-5 flex gap-3">
              <Button
                type="button"
                size="small"
                disabled={busy}
                onClick={openProjects}
              >
                Choose projects
              </Button>
              <Button
                type="button"
                size="small"
                disabled={busy || connection.selected_project_keys.length === 0}
                onClick={importIssues}
              >
                {busy
                  ? "Working…"
                  : connection.last_synced_at
                    ? "Sync now"
                    : "Import issues"}
              </Button>
            </div>
          )}
          {confirming ? (
            <JiraDisconnect
              workspaceId={workspaceId}
              siteUrl={connection.site_url}
              onCancel={() => setConfirming(false)}
              onError={(requestError) =>
                fail(requestError, "Could not disconnect Jira.")
              }
              onDisconnected={(removed) => {
                setConnection((current) =>
                  current
                    ? {
                        ...current,
                        status: "disconnected",
                        api_token: null,
                        last_synced_at: removed ? null : current.last_synced_at,
                      }
                    : null,
                );
                setConfirming(false);
                if (removed) {
                  setResult("Jira disconnected and all Jira data removed.");
                  onIngested?.();
                }
              }}
            />
          ) : (
            <Button
              type="button"
              size="small"
              className="mt-5"
              onClick={() => setConfirming(true)}
            >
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
              {connection.status === "auth_error"
                ? `Jira rejected the stored API token, so syncing is paused. Enter a new token for ${connection.site_url} to resume.`
                : `Jira is disconnected. Reconnect ${connection.site_url} to resume; already-ingested issues are re-linked, not duplicated.`}
            </p>
          ) : null}
          <FormField
            id="jira-site"
            label="Site URL"
            placeholder="acme.atlassian.net"
            value={siteValue}
            onChange={(e) => setSiteUrl(e.target.value)}
            required
          />
          <FormField
            id="jira-email"
            label="Atlassian email"
            type="email"
            autoComplete="off"
            value={emailValue}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <FormField
            id="jira-token"
            label="API token"
            type="password"
            autoComplete="off"
            hint="Create one in your Atlassian account security settings"
            value={apiToken}
            onChange={(e) => setApiToken(e.target.value)}
            required
          />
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
