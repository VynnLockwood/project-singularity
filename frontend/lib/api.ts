import type { DataView } from "./dataRoute";

export type Role = "viewer" | "editor" | "approver" | "admin" | "owner";
/** Lowest to highest; each role can do everything the ones before it can. */
export const ROLES: readonly Role[] = ["viewer", "editor", "approver", "admin", "owner"];
/** How a role is written on screen. */
export const roleName = (r: Role) => (r === "owner" ? "god admin" : r);
export interface Grant { schema: string; role: "viewer" | "editor" | "approver" | "none"; stale?: boolean }
export interface UserAccess { grants: Grant[]; cap: Role }

/** One MCP tool and whether this person's role may call it (from the server's own tool table). */
export interface McpCapability {
  name: string;
  minRole: Role;
  allowed: boolean;
  description: string;
}
export interface Capabilities {
  mcpTools: McpCapability[];
  /** one line per role, lowest first, saying what that role adds */
  roleSummary: string[];
}

export interface Me {
  id: number;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  lastLoginAt?: string | null;
  /** older servers send none */
  capabilities?: Capabilities;
  /** the databases this person reaches, with their level on each */
  access?: { all: boolean; schemas: { name: string; role: string }[] };
}

const BASE = process.env.NEXT_PUBLIC_API_BASE ?? "/api";

/** Returns the signed-in user, or null when not signed in. */
export async function getMe(): Promise<Me | null> {
  const res = await fetch(`${BASE}/me`, { credentials: "same-origin" });
  if (res.status === 401) return null;
  if (!res.ok) throw new Error(`GET /me failed: ${res.status}`);
  return (await res.json()) as Me;
}

export const googleLoginUrl = `${BASE}/auth/google/login`;

export type ExportFormat = "insert" | "copy";

/**
 * Link for the SQL export; a plain href lets the browser stream the download.
 * `insert` (the server default, so left out of the link) runs in any SQL client; `copy` is faster but psql-only.
 */
export function exportUrl(schema: string, data: boolean, format: ExportFormat = "insert"): string {
  const fmt = data && format === "copy" ? "&format=copy" : "";
  return `${BASE}/schema/export?schema=${encodeURIComponent(schema)}&data=${data ? 1 : 0}${fmt}`;
}

/** Link for the CSV export of one table's filtered, sorted view; the view is the Data tab's address state. */
export function csvUrl(table: string, schema: string, view: DataView): string {
  const q = new URLSearchParams({ schema });
  if (view.sort) {
    q.set("sort", view.sort);
    q.set("dir", view.dir);
  }
  const filters = Object.fromEntries(Object.entries(view.filters).filter(([, t]) => t !== ""));
  if (Object.keys(filters).length) q.set("filters", JSON.stringify(filters));
  if (view.inactive) q.set("inactive", "1");
  return `${BASE}/schema/tables/${encodeURIComponent(table)}/export.csv?${q}`;
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export async function logout(): Promise<void> {
  await fetch(`${BASE}/csrf`, { credentials: "same-origin" }); // makes sure the CSRF cookie exists
  await fetch(`${BASE}/auth/logout`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-CSRFToken": csrfToken() },
  });
}

// ---- generic requests ---------------------------------------------------------

export class ApiError extends Error {
  /** `data` is the whole error body, for refusals that carry more than a message (e.g. busy: runId, schema). */
  constructor(public status: number, message: string, public code?: string, public data: Record<string, unknown> = {}) {
    super(message);
  }
}

export async function call<T>(method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE", path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    if (!csrfToken()) await fetch(`${BASE}/csrf`, { credentials: "same-origin" });
    headers["X-CSRFToken"] = csrfToken();
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`${BASE}${path}`, {
    method,
    credentials: "same-origin",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, Array.isArray(data.errors) && data.errors.length ? data.errors.join("; ") : (data.error ?? `request failed (${res.status})`), data.code, data && typeof data === "object" ? data : {});
  return data as T;
}

/** Master is the default schema: its URLs carry no `schema=` param, any other schema adds one. */
const DEFAULT_SCHEMA = "master";
const schemaParam = (schema: string) => (schema === DEFAULT_SCHEMA ? "" : `schema=${encodeURIComponent(schema)}`);
/** Appends the schema param to a path, picking `?` or `&` as needed. */
function withSchema(path: string, schema: string): string {
  const sp = schemaParam(schema);
  if (!sp) return path;
  return `${path}${path.includes("?") ? "&" : "?"}${sp}`;
}

// ---- changes ------------------------------------------------------------------

export type ChangeStatus = "pending" | "rejected" | "applied" | "failed" | "stale";

export interface Violation {
  severity: "block" | "warn";
  message: string;
  suggestion?: string;
}

export interface Change {
  id: number;
  status: ChangeStatus;
  kind: "schema" | "data" | "config" | "sql";
  source: string;
  requester: string;
  prompt: string;
  createdAt: string;
  decidedBy: string | null;
  error: string;
  decisionNote: string;
  tables: string[];
  /** schema the change targets; absent means master */
  schema?: string;
  diff: string[];
  sql?: string[];
  /** the stored operations; a raw SQL change holds one {op: "raw_sql", sql, reason} */
  operations?: { op: string; sql?: string; reason?: string }[];
  check: { violations?: Violation[]; errors?: string[] };
  decidedAt?: string | null;
  appliedAt?: string | null;
  /** applied changes only: whether the server can undo it automatically */
  reversible?: boolean | null;
  /** the id of the change this one reverts */
  reverts?: number | null;
}

export const getQueue = () => call<{ changes: Change[] }>("GET", "/queue").then((r) => r.changes ?? []);
export interface ChangeFilters { status?: ChangeStatus; kind?: Change["kind"]; schema?: string; mine?: boolean }
export const listChanges = (f: ChangeFilters, limit: number) => {
  const q = new URLSearchParams();
  if (f.status) q.set("status", f.status);
  if (f.kind) q.set("kind", f.kind);
  if (f.schema) q.set("schema", f.schema);
  if (f.mine) q.set("mine", "1");
  q.set("limit", String(limit));
  return call<{ changes: Change[]; more?: boolean }>("GET", `/changes?${q}`).then((r) => ({ changes: r.changes ?? [], more: r.more === true }));
};
/** One change with its operations and SQL (the list leaves them out). */
export const getChange = (id: number) => call<Change>("GET", `/changes/${id}`);
export const decide = (id: number, action: "approve" | "reject", note = "") =>
  call<Change>("POST", `/changes/${id}/${action}`, note ? { note } : {});

// ---- background jobs ----------------------------------------------------------

/** A long action running in the background: poll `getJob(id)` until `state` is done or failed. */
export interface BackgroundJob {
  id: number;
  kind: string;
  /** What it works on, e.g. "change:135". One live job per target. */
  target: string;
  state: "queued" | "running" | "done" | "failed";
  error: string;
  phase: string;
  done: number;
  total: number | null;
  item: string | null;
  stage_started: string | null;
  activity: Activity[];
  result: Record<string, unknown> | null;
  created_at: string;
  finished_at: string | null;
}
export const getJob = (id: number) => call<BackgroundJob>("GET", `/jobs/${id}`);
/** Jobs of one target, newest first. */
export const jobsFor = (target: string) =>
  call<{ jobs: BackgroundJob[] }>("GET", `/jobs?target=${encodeURIComponent(target)}`).then((r) => r.jobs ?? []);
/** Jobs that run or wait now (the ones to re-attach to after a reload). */
export const liveJobs = () => call<{ jobs: BackgroundJob[] }>("GET", "/jobs?live=1").then((r) => r.jobs ?? []);
/** Starts the approve in the background (202 with the job; a second call returns the same job). */
/** Starts the revert in the background (202 with the job; a second call returns the same job). */
export const revertAsync = (id: number) => call<BackgroundJob>("POST", `/changes/${id}/revert?async=1`, {});
export const approveAsync = (id: number) => call<BackgroundJob>("POST", `/changes/${id}/approve?async=1`, {});

// ---- chat ---------------------------------------------------------------------

export interface ChatMessage {
  id: number;
  role: "user" | "assistant" | "tool";
  content: string;
  toolCalls?: string[];
  toolName?: string;
}

export interface ConversationSummary {
  id: number;
  title: string;
  model: string;
  updatedAt: string;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ChatMessage[];
  changes: Change[];
}

export const listConversations = () =>
  call<{ conversations: ConversationSummary[] }>("GET", "/chat/conversations").then((r) => r.conversations);
export const createConversation = () => call<ConversationSummary>("POST", "/chat/conversations", {});
export const getConversation = (id: number) => call<ConversationDetail>("GET", `/chat/conversations/${id}`);

/**
 * The user's own provider key, kept in this browser only. Sent per request and never
 * stored server-side; empty string means "use the server's configured key".
 */
const KEY_STORAGE = "singularity.chatApiKey";

export function getChatApiKey(): string {
  try {
    return window.localStorage.getItem(KEY_STORAGE) ?? "";
  } catch {
    return "";
  }
}

export function setChatApiKey(key: string): void {
  try {
    if (key) window.localStorage.setItem(KEY_STORAGE, key);
    else window.localStorage.removeItem(KEY_STORAGE);
  } catch {
    /* storage unavailable (private mode): the key just won't persist */
  }
}

export const sendMessage = (id: number, content: string) =>
  call<{ messages: ChatMessage[]; changes: Change[] }>("POST", `/chat/conversations/${id}/messages`, {
    content,
    apiKey: getChatApiKey(),
  });

// ---- schema -------------------------------------------------------------------

export interface GraphColumn {
  name: string;
  type: string;
  nullable: boolean;
  primaryKey: boolean;
}
export interface GraphTable {
  name: string;
  comment: string | null;
  rowEstimate: number;
  columns: GraphColumn[];
}
export interface Relation {
  from: { table: string; column: string };
  to: { table: string; column: string };
}
export interface SchemaGraph {
  tables: GraphTable[];
  relations: Relation[];
}
export const getGraph = (schema: string = DEFAULT_SCHEMA) => call<SchemaGraph>("GET", withSchema("/schema/graph", schema));

export interface SchemaInfo {
  name: string;
  tables: number;
  comment: string | null;
}
export const getSchemas = () => call<{ schemas: SchemaInfo[] }>("GET", "/schema/schemas").then((r) => r.schemas);

export interface TableDetailColumn {
  name: string;
  type: string;
  nullable: boolean;
  default: string | null;
  comment: string | null;
  identity: boolean;
}
export interface TableDetail {
  name: string;
  comment: string | null;
  columns: TableDetailColumn[];
  constraints: { name: string; kind: string; definition: string }[];
  indexes: { name: string; definition: string }[];
  /** audit columns the server hides by default */
  hiddenColumns: string[];
}
export const getTable = (name: string, schema: string = DEFAULT_SCHEMA) =>
  call<TableDetail>("GET", withSchema(`/schema/tables/${encodeURIComponent(name)}`, schema));

// ---- search -------------------------------------------------------------------

export interface SearchHit {
  kind: "table" | "column";
  table: string;
  /** schema the hit belongs to; absent means master */
  schema?: string;
  column: string | null;
  confidence: number;
  description: string;
}
export interface SearchResult {
  results: SearchHit[];
  confident: boolean;
  suggestion: string | null;
}
export const searchSchema = (q: string, schema: string = DEFAULT_SCHEMA) =>
  call<SearchResult>("GET", withSchema(`/search?q=${encodeURIComponent(q)}`, schema));
/** Starts the reindex in the background; its job ends with {embedded, unchanged, removed} in `result`. */
export const reindexAsync = (rebuild = false) => call<BackgroundJob>("POST", "/search/reindex?async=1", { rebuild });

// ---- grid ---------------------------------------------------------------------

export interface GridColumn {
  name: string;
  type: string;
  nullable: boolean;
  readOnly: boolean;
  references: { table: string; column: string } | null;
}
export type Row = Record<string, unknown>;
export interface RowsPage {
  table: string;
  total: number;
  offset: number;
  limit: number;
  /** name of the table's primary key column (e.g. "province_id"); older servers send none, meaning "id" */
  primaryKey?: string | null;
  columns: GridColumn[];
  rows: Row[];
}
export interface RowsQuery {
  offset: number;
  limit: number;
  sort?: string;
  dir?: "asc" | "desc";
  filters?: Record<string, string>;
  inactive?: boolean;
}
export const getRows = (table: string, q: RowsQuery, schema: string = DEFAULT_SCHEMA) => {
  const p = new URLSearchParams({ offset: String(q.offset), limit: String(q.limit) });
  if (q.sort) p.set("sort", q.sort);
  if (q.dir) p.set("dir", q.dir);
  if (q.inactive) p.set("inactive", "1");
  if (schema !== DEFAULT_SCHEMA) p.set("schema", schema);
  const filters = Object.fromEntries(Object.entries(q.filters ?? {}).filter(([, v]) => v));
  if (Object.keys(filters).length) p.set("filters", JSON.stringify(filters));
  return call<RowsPage>("GET", `/schema/tables/${encodeURIComponent(table)}/rows?${p}`);
};
export interface RefOptions {
  labelColumn: string | null;
  truncated: boolean;
  options: { id: number | string; label: string }[];
}
export const getOptions = (table: string, schema: string = DEFAULT_SCHEMA) =>
  call<RefOptions>("GET", withSchema(`/schema/tables/${encodeURIComponent(table)}/options?limit=200`, schema));

export type Operation = Record<string, unknown>;
export const proposeChange = (operations: Operation[], prompt: string, source: "grid" | "web" = "grid", schema: string = DEFAULT_SCHEMA) =>
  call<Change>("POST", "/changes", schema === DEFAULT_SCHEMA ? { operations, source, prompt } : { operations, source, prompt, schema });

// ---- duplicates ---------------------------------------------------------------

export type GroupStatus = "open" | "dismissed" | "merge_pending" | "merged";
export interface DuplicateSummary {
  id: number;
  table: string;
  fields: string[];
  memberIds: number[];
  score: number;
  status: GroupStatus;
  detectedAt: string;
  mergeChange: number | null;
}
export interface DuplicateDetail extends DuplicateSummary {
  /** primary key column of the table; older servers send none, meaning "id" */
  primaryKey?: string;
  /** audit columns the server left out of members (older servers send none) */
  hiddenColumns?: string[];
  members: Record<string, unknown>[];
  referencedBy: { table: string; column: string }[];
}
export interface ScanResult {
  table: string;
  scanned: number;
  truncated: boolean;
  groups: number;
  new: number;
  removed: number;
  fields: string[];
}
export const listDuplicates = (table?: string) =>
  call<{ groups: DuplicateSummary[]; tables: Record<string, number> }>(
    "GET", `/duplicates${table ? `?table=${encodeURIComponent(table)}` : ""}`);
export const getDuplicate = (id: number) => call<DuplicateDetail>("GET", `/duplicates/${id}`);
/** Starts the scan in the background; its job ends with a ScanResult in `result`. */
export const scanDuplicatesAsync = (table: string, threshold?: number) =>
  call<BackgroundJob>("POST", "/duplicates/scan?async=1", threshold === undefined ? { table } : { table, threshold });
export const dismissDuplicate = (id: number) => call<DuplicateSummary>("POST", `/duplicates/${id}/dismiss`, {});
export const reopenDuplicate = (id: number) => call<DuplicateSummary>("POST", `/duplicates/${id}/reopen`, {});
export const mergeDuplicate = (id: number, survivorId: number) =>
  call<{ group: DuplicateSummary; change: Change }>("POST", `/duplicates/${id}/merge`, { survivorId });

// ---- MCP connection tokens ----------------------------------------------------

export interface McpToken {
  id: number;
  name: string;
  prefix: string;
  createdAt: string;
  lastUsedAt: string | null;
}
export const listTokens = () => call<{ tokens: McpToken[] }>("GET", "/mcp-tokens").then((r) => r.tokens);
export const createToken = (name: string) =>
  call<{ id: number; name: string; prefix: string; token: string }>("POST", "/mcp-tokens", { name });
export const revokeToken = (id: number) => call<{ ok: boolean }>("DELETE", `/mcp-tokens/${id}`);

// ---- settings: quality knobs, rules, team -------------------------------------

/** Same pattern as the server (settings_app/tunables.py) for a chat model id. */
export const CHAT_MODEL_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$/;
export const CHAT_MODELS_MAX = 50;
export interface Tunable {
  key: string;
  label: string;
  help: string;
  kind: "int" | "float" | "model" | "choice" | "models" | "bool";
  min: number | null;
  max: number | null;
  default: number | string | boolean | string[];
  value: number | string | boolean | string[];
  overridden: boolean;
  options?: string[];
}
/** `keySet` says which chat providers have an API key in the server environment — booleans only, never the value. */
export interface SettingsPayload {
  settings: Tunable[];
  keySet: Record<string, boolean>;
}
export const getSettings = () => call<SettingsPayload>("GET", "/settings");
/** value null resets a setting to the singularity.yaml default */
export const saveSettings = (changes: Record<string, number | string | boolean | string[] | null>) =>
  call<SettingsPayload>("PATCH", "/settings", changes);

export interface Rule {
  id: number;
  name: string;
  type: string;
  params: Record<string, unknown>;
  severity: "block" | "warn";
  enabled: boolean;
  description: string;
  version: number;
}
export interface RuleVersion {
  version: number;
  action: string;
  changedBy: string | null;
  createdAt: string;
}
export const listRules = () => call<{ rules: Rule[] }>("GET", "/rules").then((r) => r.rules);
export const updateRule = (id: number, fields: Partial<Pick<Rule, "params" | "severity" | "enabled" | "description">>) =>
  call<Rule>("PATCH", `/rules/${id}`, fields);
export const ruleVersions = (id: number) => call<{ versions: RuleVersion[] }>("GET", `/rules/${id}/versions`).then((r) => r.versions);
export const rollbackRule = (id: number, version: number) => call<Rule>("POST", `/rules/${id}/rollback`, { version });

// ---- users (admin only) -------------------------------------------------------

/** A person who may sign in; `active: false` means their access is off (web and MCP). */
export interface User {
  id: number;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  lastLoginAt: string | null;
  /** sent by the Users endpoints: what they can reach */
  access?: { all: boolean; schemas: { name: string; role: string }[] };
}
export const listUsers = () => call<{ users: User[] }>("GET", "/users").then((r) => r.users ?? []);
export const getUserAccess = (id: number) => call<UserAccess>("GET", `/users/${id}/access`);
export const setUserAccess = (id: number, grants: Grant[]) => call<UserAccess>("PUT", `/users/${id}/access`, { grants });
export const createUser = (body: { email: string; role: Role; name?: string; access?: Grant[] }) => call<User>("POST", "/users", body);
export const updateUser = (id: number, fields: { role?: Role; active?: boolean }) => call<User>("PATCH", `/users/${id}`, fields);

// ---- scripts: pg_dump-style SQL intake (editor only) ---------------------------

export interface GateHit { rule: string; severity: string; message: string; op_index?: number; suggestion?: string | null }

export interface ScriptReport {
  ok: boolean;
  script_id: number;
  statements: number;
  mapping_used: string | null;
  /** The database the check ran against, why, and the one the file itself names (master_thach.x). */
  schema?: string;
  schema_source?: "chosen" | "detected" | "default";
  detected_schema?: string | null;
  errors: { kind: string; line: number; statement: string; message: string; fix?: string }[];
  errors_truncated?: number;
  ignored: { line: number; statement: string }[];
  ignored_truncated?: number;
  skipped?: { line: number; statement: string; reason: string; kind: string }[];
  skipped_truncated?: number;
  /** Background check: only a report that is still running or failed carries these. */
  state?: "running" | "done" | "failed";
  phase?: string;
  message?: string;
  ops_summary?: { total: number; by_op: Record<string, number>; tables: string[] };
  /** Changes the check made to pass the rules (scripts.autoFix), never silent. */
  adjusted?: { rule: string; count: number; change: string }[];
  /** One plain line saying why a failed check failed ("" when it passed). */
  summary?: string;
  gate?: {
    errors: string[]; truncated?: number;
    blocked?: GateHit[]; warnings?: GateHit[];
    /** One entry per rule: how many hits, one example and the rule's own suggestion. */
    groups?: { rule: string; severity: "block" | "warn"; count: number; example: string; suggestion: string | null }[];
  };
  tables?: { name: string; source: string; rows: number; orphans: number; sample_orphans: { line: number; row: number; column: string; value: string; parent: string }[] }[];
  dry_run?: { ok: boolean; skipped: boolean; error: string | null; rows_loaded: Record<string, number> };
  /** Real progress of a running check (see JobProgress); `activity` stays after it ends. */
  done?: number;
  total?: number | null;
  item?: string | null;
  stage_started?: string | null;
  activity?: Activity[];
  /** The background submit of this script, once one was asked for. */
  submit?: JobProgress;
}

export interface Activity { at: string; text: string }
export interface JobProgress {
  state?: "running" | "done" | "failed";
  message?: string;
  phase?: string;
  done?: number;
  total?: number | null;
  item?: string | null;
  stage_started?: string | null;
  activity?: Activity[];
}

export interface ScriptInfo {
  id: number;
  name: string;
  sha256?: string;
  size: number;
  status: string;
  change_id: number | null;
  created_at?: string;
  expires_at?: string;
  report?: ScriptReport | null;
}

/** multipart upload — call() is JSON-only, so hit fetch directly. */
export async function uploadScript(file: File): Promise<{ script_id: number; sha256: string; size: number }> {
  if (!csrfToken()) await fetch(`${BASE}/csrf`, { credentials: "same-origin" });
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`${BASE}/scripts`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-CSRFToken": csrfToken() },
    body: fd,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.error ?? `upload failed (${res.status})`);
  return data;
}

/** Paste path: the file picker isn't the only way in — send SQL text directly. */
export const pasteScript = (name: string, content: string) =>
  call<{ script_id: number; sha256: string; size: number }>("POST", "/scripts", { name, content });

/** What the page needs before a file is chosen: the largest file and the size of one upload part. */
export const getScriptLimits = () => call<{ max_bytes: number; chunk_bytes: number }>("GET", "/scripts/limits");

const RETRIES = 3;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** One part, with XMLHttpRequest because fetch cannot say how much of a request body has been sent. */
function putPart(url: string, part: Blob, onSent: (loaded: number) => void, signal?: AbortSignal) {
  return new Promise<{ status: number; error?: string }>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const end = () => signal?.removeEventListener("abort", abort);
    xhr.open("PUT", url);
    xhr.setRequestHeader("X-CSRFToken", csrfToken());
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => onSent(e.loaded);
    xhr.onload = () => {
      end();
      let error: string | undefined;
      try { error = JSON.parse(xhr.responseText).error; } catch { /* not JSON: a proxy's page */ }
      resolve({ status: xhr.status, error });
    };
    xhr.onerror = () => { end(); reject(new Error("network")); };
    xhr.onabort = () => { end(); reject(new DOMException("aborted", "AbortError")); };
    signal?.addEventListener("abort", abort);
    xhr.send(part);
  });
}

/** Big files go up in parts (resumable): begin, put each part (3 retries, asking the server what it has), complete. */
export async function uploadScriptChunked(
  file: File, onProgress: (done: number, total: number) => void, signal?: AbortSignal,
): Promise<{ script_id: number; sha256: string; size: number }>;
/** `kind: "import"` stops after the last part: the import run completes the upload itself, so only the id comes back. */
export async function uploadScriptChunked(
  file: File, onProgress: (done: number, total: number) => void, signal: AbortSignal | undefined, kind: "import",
): Promise<{ upload_id: number }>;
export async function uploadScriptChunked(
  file: File,
  onProgress: (done: number, total: number) => void,
  signal?: AbortSignal,
  kind?: "import",
): Promise<{ script_id: number; sha256: string; size: number } | { upload_id: number }> {
  const begin = await call<{ upload_id: number; chunk_bytes: number; chunks: number }>(
    "POST", "/scripts/uploads", { name: file.name, size: file.size, ...(kind ? { kind } : {}) });
  const base = `/scripts/uploads/${begin.upload_id}`;
  let reported = 0;   // never goes back, also when a part is sent again
  const report = (done: number) => { reported = Math.max(reported, Math.min(done, file.size)); onProgress(reported, file.size); };
  report(0);
  for (let n = 0; n < begin.chunks; n++) {
    const start = n * begin.chunk_bytes;
    const part = file.slice(start, Math.min(file.size, start + begin.chunk_bytes));
    for (let attempt = 0; ; attempt++) {
      if (signal?.aborted) throw new DOMException("aborted", "AbortError");
      try {
        const res = await putPart(`${BASE}${base}/${n}`, part, (loaded) => report(start + loaded), signal);
        if (res.status >= 200 && res.status < 300) break;
        const message = res.error ?? `upload failed (${res.status})`;
        if (res.status < 500) throw new ApiError(res.status, message);
        throw new Error(message);
      } catch (e) {
        if (e instanceof ApiError || (e instanceof DOMException && e.name === "AbortError")) throw e;
        if (attempt >= RETRIES) throw new ApiError(0, "The connection dropped while sending the file. Try again.");
        await sleep(300 * 2 ** attempt);
        // it may have arrived although the answer was lost: ask before sending it again
        const have = await call<{ received: number[] }>("GET", base).then((r) => r.received, () => null);
        if (have?.includes(n)) break;
      }
    }
    if (reported < start + part.size) report(start + part.size);
  }
  if (kind === "import") return { upload_id: begin.upload_id };
  return call("POST", `${base}/complete`, {});
}

/** Starts the check in the background; poll getScript(id).report.state until it is done or failed. */
const validateBody = (mapping?: unknown, schema?: string) => ({ ...(mapping ? { mapping } : {}), ...(schema ? { schema } : {}) });
/** `schema` omitted = detect it from the file (the server falls back to master). */
export const validateScriptAsync = (id: number, mapping?: unknown, schema?: string) =>
  call<{ state: "running" }>("POST", `/scripts/${id}/validate?async=1`, validateBody(mapping, schema));

export const validateScript = (id: number, mapping?: unknown, schema?: string) =>
  call<ScriptReport>("POST", `/scripts/${id}/validate`, validateBody(mapping, schema));
export const submitScript = (id: number, note = "") =>
  call<{ change_id: number }>("POST", `/scripts/${id}/submit`, { note });
/** Starts the submit in the background; poll getScript(id) until its status is "submitted" or report.submit failed. */
export const submitScriptAsync = (id: number, note = "") =>
  call<{ state?: "running"; change_id?: number }>("POST", `/scripts/${id}/submit?async=1`, { note });
export const listScripts = () => call<{ scripts: ScriptInfo[] }>("GET", "/scripts").then((r) => r.scripts);
export const getScript = (id: number) => call<ScriptInfo>("GET", `/scripts/${id}`);
