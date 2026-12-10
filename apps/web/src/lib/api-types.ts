export type AuthenticatedUser = {
  id: string;
  email: string;
  display_name: string | null;
};

export type WorkspaceRole = "OWNER" | "EDITOR" | "VIEWER";

export type WorkspacePermission =
  | "sources.write"
  | "members.manage"
  | "roles.manage"
  | "workspace.update"
  | "workspace.delete";

export type WorkspaceSummary = {
  id: string;
  name: string;
  description: string | null;
  role: string;
  /** What the caller's role lets them do. Mirrors `app.permissions.Permission`.
   *  Authoritative: a custom role (US-21) has a name of its own, so `role`
   *  cannot be compared against to decide what to show. */
  permissions: WorkspacePermission[];
  created_at: string;
};

export type WorkspaceRoleDefinition = {
  id: string | null;
  name: string;
  description: string | null;
  permissions: WorkspacePermission[];
  built_in: boolean;
  member_count: number;
};

export type WorkspaceInvite = {
  id: string;
  email: string;
  role: string;
  role_id: string | null;
  expires_at: string;
  token: string;
};

export type WorkspaceInviteAcceptance = {
  workspace_id: string;
  role: string;
};

export type WorkspaceMember = {
  user_id: string;
  name: string | null;
  email: string | null;
  role: string;
  role_id: string | null;
  permissions: WorkspacePermission[];
  created_at: string;
};

export type IngestResult = {
  repo: string;
  pull_requests: number;
  issues: number;
};

/** Mirrors `app.models.data_source.SyncStatus`. */
export type SourceSyncStatus = "PENDING" | "SUCCESS" | "FAILED";

/** Mirrors the `KIND_*` constants in `app.sources.base` and the `kind` values
 *  `data_sources` holds. */
export type SourceKind = "github" | "upload" | "slack" | "discord" | "jira";

/** The providers connected through an authorisation flow rather than a URL. */
export type ChatKind = "slack" | "discord";

export type WorkspaceSource = IngestResult & {
  total_items: number;
  kind: string;
  /** Sections, for an uploaded document. Which counts are meaningful depends
   *  on `kind`; the rest are zero. */
  sections: number;
  /** Channels and messages, for a chat source. */
  channels: number;
  messages: number;
  /** What to call the source on screen when its reference is not already its
   *  name: the filename for an upload, the team or server name for a chat
   *  source whose `repo` holds a Slack team id. Null for a repository. */
  display_name: string | null;
  status: SourceSyncStatus;
  /** ISO-8601. When ingestion last *started*, null for a repo ingested before
   *  sync state was recorded. */
  last_attempted_at: string | null;
  /** ISO-8601. When data last landed. Deliberately separate from the attempt:
   *  a source can be failing and still be showing three-day-old data. */
  last_synced_at: string | null;
  last_error: string | null;
  /** T-12.1: which kind of failure, so a row can offer the right fix. */
  last_error_code: SourceFailureCategory | null;
  last_synced_by: string | null;
  last_synced_by_name: string | null;
};

/** Mirrors `app.services.source_failures.FailureCategory`. */
export type SourceFailureCategory =
  | "AUTH"
  | "NOT_FOUND"
  | "RATE_LIMIT"
  | "UPSTREAM"
  | "GRAPH"
  | "UNKNOWN";

/**
 * T-12.1: one unresolved ingestion failure.
 *
 * The server decides `needs_reauth` and `can_retry` rather than the page
 * inferring them from the category: which failures a sign-in can fix is a fact
 * about the GitHub integration, and a second copy of that rule in TypeScript
 * would be a second place for it to go stale.
 */
export type SourceFailure = {
  repo: string;
  kind: string;
  category: SourceFailureCategory;
  /** Short noun phrase for the badge, e.g. "Authorization expired". */
  label: string;
  /** What the server recorded when it failed. */
  message: string | null;
  /** What the reader should do, in one sentence. */
  advice: string;
  needs_reauth: boolean;
  can_retry: boolean;
  last_attempted_at: string | null;
  /** Kept for a failing source: the graph is still showing data this old. */
  last_synced_at: string | null;
  last_synced_by_name: string | null;
};

/** The node labels the graph holds today. Requirement/Decision/Evidence come
 *  from the Connection Agent, which is not built, so they are not modelled. */
export type GraphNodeType =
  | "Author"
  | "PullRequest"
  | "Issue"
  | "Document"
  | "DocumentSection"
  | "Channel"
  | "Message"
  | "JiraIssue";

/** What `POST /api/workspaces/{id}/uploads` answers (US-09). */
export type UploadResult = {
  filename: string;
  /** How Cortex read the file: "pdf", "word" or "text". */
  format: string;
  sections: number;
  /** True when this filename was already here, so the reader is told their
   *  re-upload replaced it rather than added a second copy. */
  replaced: boolean;
};

/** A chat provider this workspace has authorised (US-08). Never carries a token. */
export type ChatConnection = {
  kind: string;
  /** The Slack team id or Discord guild id. */
  external_ref: string;
  display_name: string;
  installed_by_name: string | null;
};

/** The workspace's Jira Cloud connection. The token is only ever a mask. */
export type JiraConnection = {
  site_url: string;
  email: string;
  api_token: string | null;
  status:
    | "connected"
    | "syncing"
    | "auth_error"
    | "rate_limited"
    | "error"
    | "disconnected";
  selected_project_keys: string[];
  last_synced_at: string | null;
  workspace_id: string;
};

export type JiraProject = { key: string; name: string };

export type JiraImportResult = { site: string; issues: number };

/** One channel offered in the picker before ingestion. */
export type ChannelOption = {
  id: string;
  name: string;
};

export type ChatIngestResult = {
  source: string;
  channels: number;
  messages: number;
};

export type GraphNode = {
  /** "PullRequest:42" — a GitHub id alone is not unique across labels. Uploaded
   *  and chat ids are prefixed strings containing slashes:
   *  "DocumentSection:upload/4f1c/0", "Message:slack/C1/1.2". */
  key: string;
  id: number | string | null;
  type: GraphNodeType;
  title: string;
  url: string | null;
  state: string | null;
  repo: string | null;
  number: number | null;
};

export type GraphEdge = {
  source: string;
  target: string;
  type: string;
  /** US-23: "agent" for Connection Agent edges, "manual" for drawn ones, else null. */
  origin?: "agent" | "manual" | null;
  relationship_type?: string | null;
  confidence?: number | null;
  created_at?: string | null;
};

/** US-23: one `pending_review` relationship the Connection Agent suggests. */
export type ConnectionSuggestion = {
  id: string;
  relationship_type: string;
  confidence: number;
  evidence: string | null;
  created_at: string | null;
  source: { key: string; type: string; title: string; url: string | null };
  target: { key: string; type: string; title: string; url: string | null };
};

export type ConnectionSummary = {
  enabled: boolean;
  pending_review: number;
  /** Artifacts by analysis status: pending | running | done | failed | unanalysed. */
  analysis: Record<string, number>;
  detection_status?: "idle" | "queued" | "running" | "complete" | "limited" | "failed";
  run_id?: string | null;
  last_run?: { created: number; pending: number; updated: number; failed: number; considered: number; limited: boolean } | null;
};

export type ConnectionDetectionPlan = {
  revision: string;
  artifacts: number;
  candidate_pairs: number;
  comparisons: number;
  max_requests: number;
  auto_add_above: number;
  review_floor: number;
  run_limit: number;
};

export type GraphOrigin = {
  key: string;
  type: string;
  title: string;
  url: string;
  relationship: string | null;
  direction: "incoming" | "outgoing" | null;
};

export type GraphNodeDetails = {
  key: string;
  id: number | string | null;
  type: string;
  title: string;
  content: string | null;
  attributes: Record<string, unknown>;
  origins: GraphOrigin[];
};

export type GraphEdgeDetails = {
  key: string;
  type: string;
  title: string;
  content: string;
  source: GraphNodeDetails;
  target: GraphNodeDetails;
  attributes: Record<string, unknown>;
  origins: GraphOrigin[];
};

export type GraphSelection =
  | { kind: "node"; key: string }
  | { kind: "edge"; edge: GraphEdge }
  | null;

export type WorkspaceGraph = {
  workspace_id: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** Server hit a node/edge ceiling, so the canvas is showing a subset. */
  truncated: boolean;
};

export type WorkspaceDashboardMetrics = {
  workspace_id: string;
  total_nodes: number;
  total_edges: number;
  active_flags: number;
  connected_sources: number;
  flags_truncated: boolean;
  generated_at: string;
};

export type GraphTimelineEvent = {
  event_id: string;
  occurred_at: string;
  actor: string;
  action: string;
  summary: string;
};

export type GraphTimelineChanges<T> = {
  added: T[];
  removed: T[];
  updated: { before: T; after: T }[];
};

export type GraphTimelineDiff = {
  nodes: GraphTimelineChanges<GraphNode>;
  edges: GraphTimelineChanges<GraphEdge>;
};

export type GraphTimelineState = {
  event: GraphTimelineEvent;
  graph: WorkspaceGraph;
  diff: GraphTimelineDiff;
};

/** Mirrors `app.pruning.detect.FlagRule`. */
export type FlagRule = "STALE" | "CONTRADICTED" | "THIN";

/** Mirrors `app.pruning.detect.Severity`. */
export type FlagSeverity = "HIGH" | "MEDIUM" | "LOW";

export type FlagTarget = {
  /** The canvas key, so a flag can point at the node it is about. */
  key: string;
  type: string;
  title: string;
  url: string | null;
  /** False when the item has left the graph since the finding was made (T-30.4). */
  present?: boolean;
};

/** One fact that produced a flag, so the reader can judge it (US-28 AC4). */
export type FlagEvidence = {
  label: string;
  detail: string;
  /** The line the fact was measured against, when there is one (T-30.4). */
  threshold?: string | null;
};

/** Mirrors `app.models.flag_review.ReviewDecision`. */
export type FlagReviewDecision = "resolved" | "dismissed";

/** A standing review of a flag (US-32). Null on the flag while it awaits review. */
export type FlagReview = {
  decision: FlagReviewDecision;
  reason: string | null;
  /** Null when the reviewer has since left the workspace. */
  reviewed_by_name: string | null;
  reviewed_at: string;
};

/** Where a flag came from: the deterministic rules, Jev, or both on one pair. */
export type FlagSource = "rule" | "jev" | "rule+jev";

/**
 * US-28: one finding from the Pruning Agent.
 *
 * `label` and `summary` come from the server rather than being rebuilt here:
 * the wording belongs with the rule that produced it, or the two drift.
 */
export type WorkspaceFlag = {
  id: string;
  rule: FlagRule;
  label: string;
  severity: FlagSeverity;
  summary: string;
  targets: FlagTarget[];
  evidence: FlagEvidence[];
  source?: FlagSource;
  review?: FlagReview | null;
};

/** US-30: whether the Jev contradiction check can run, and its last run. */
export type ContradictionCheckStatus = {
  enabled: boolean;
  status: "idle" | "queued" | "running" | "complete" | "limited" | "failed";
  run_id: string | null;
  last_run: {
    checked: number;
    contradictions: number;
    unchanged: number;
    failed: number;
    limited: boolean;
  } | null;
};

/** What a contradiction check would cost, shown before an editor starts one. */
export type ContradictionCheckPlan = {
  revision: string;
  artifacts: number;
  candidate_pairs: number;
  already_checked: number;
  comparisons: number;
  max_requests: number;
  threshold: number;
  subject_floor: number;
  run_limit: number;
};

export type WorkspaceFlags = {
  workspace_id: string;
  /** When the rules ran. They run on the request, so it is effectively now. */
  generated_at: string;
  flags: WorkspaceFlag[];
  /** The item ceiling was reached, so the rules saw a subset of the workspace. */
  truncated: boolean;
};

/** What a comment can be attached to. Mirrors `app.models.graph_comment.CommentTarget`. */
export type CommentTarget = "node" | "edge";

/**
 * T-27.1: one comment on a node or an edge.
 *
 * `author_id` and `author_name` are null for a comment whose author has left
 * the workspace or deleted their account. The comment stays: a discussion other
 * people took decisions from must not be rewritten.
 */
export type GraphComment = {
  id: string;
  target_kind: CommentTarget;
  target_key: string;
  body: string;
  author_id: string | null;
  author_name: string | null;
  created_at: string;
};

/** T-27.4: how many comments one target holds, and how many this reader has not seen. */
export type CommentActivity = {
  target_kind: CommentTarget;
  target_key: string;
  total: number;
  unseen: number;
};


export type SourceOption = {
  kind: "github" | "upload" | "jira" | "slack" | "discord";
  available: boolean;
  reason: string | null;
};

export type SourceOptions = {
  can_manage_sources: boolean;
  providers: SourceOption[];
};
