// Typed same-origin API client. The browser only ever talks to /api/* on this origin;
// Next.js proxies to the backend server-side (see next.config.ts).
import type {
  Answer, ChatMessage, ChatSession, CreatedInvitation, DocumentDetail, DocumentSummary,
  ExtractionExport, Firm, FirmMember, FirmOps, InvitationPreview, Me, PageInfo, PendingInvitation,
  Role, UploadResult, Workspace, WorkspaceDetail,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details?: Record<string, unknown>) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
  get isNotFound() { return this.status === 404; }
  get isUnauthenticated() { return this.status === 401; }
  get isForbidden() { return this.status === 403; }
}

// CSRF token lives only in memory (set from /auth/me, login, signup responses).
let csrfToken: string | null = null;
export function setCsrfToken(token: string | null) { csrfToken = token; }

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;
export function setUnauthorizedHandler(fn: UnauthorizedHandler | null) { onUnauthorized = fn; }

const enc = encodeURIComponent;

function friendlyFallback(status: number): string {
  if (status === 404) return "Not found.";
  if (status === 403) return "You don't have permission to do that.";
  if (status === 401) return "Your session has ended. Please sign in again.";
  if (status === 413) return "That upload is too large.";
  if (status === 429) return "Too many requests. Please wait a moment and try again.";
  if (status >= 500) return "The server ran into a problem. Please try again.";
  return "Request failed.";
}

interface RequestOpts {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  form?: FormData;
  /** Skip the global 401 redirect (used by /auth/me probe and auth pages). */
  silent401?: boolean;
  signal?: AbortSignal;
}

async function request<T>(path: string, opts: RequestOpts = {}): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  let body: BodyInit | undefined;
  if (opts.form) {
    body = opts.form;
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method, headers, body, credentials: "same-origin", cache: "no-store", signal: opts.signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "network_error", "Can't reach the server. Check your connection and try again.");
  }

  if (res.status === 204) return undefined as T;

  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const payload: unknown = isJson ? await res.json().catch(() => null) : null;

  if (!res.ok) {
    const err = (payload as { error?: { code?: string; message?: string; details?: Record<string, unknown> } } | null)?.error;
    const apiErr = new ApiError(res.status, err?.code || `http_${res.status}`, err?.message || friendlyFallback(res.status), err?.details);
    if (res.status === 401 && !opts.silent401 && onUnauthorized) onUnauthorized();
    throw apiErr;
  }
  return payload as T;
}

const ws = (id: string) => `/workspaces/${enc(id)}`;
const doc = (wsId: string, docId: string) => `${ws(wsId)}/documents/${enc(docId)}`;

export const api = {
  // Auth
  me: () => request<Me>("/auth/me", { silent401: true }),
  login: (b: { email: string; password: string }) => request<Me>("/auth/login", { method: "POST", body: b, silent401: true }),
  signup: (b: { email: string; password: string; full_name: string; firm_name: string }) =>
    request<Me>("/auth/signup", { method: "POST", body: b, silent401: true }),
  logout: () => request<void>("/auth/logout", { method: "POST", silent401: true }),
  switchFirm: (firm_id: string) => request<Me>("/auth/switch-firm", { method: "POST", body: { firm_id } }),
  invitation: (token: string) => request<InvitationPreview>(`/invitations/${enc(token)}`, { silent401: true }),
  acceptInvitation: (token: string, b: { full_name: string; password: string }) =>
    request<Me>(`/invitations/${enc(token)}/accept`, { method: "POST", body: b, silent401: true }),

  // Firm admin
  firm: () => request<Firm>("/firm"),
  members: () => request<FirmMember[]>("/firm/members"),
  updateMember: (userId: string, role: Role) => request<FirmMember>(`/firm/members/${enc(userId)}`, { method: "PATCH", body: { role } }),
  removeMember: (userId: string) => request<void>(`/firm/members/${enc(userId)}`, { method: "DELETE" }),
  createInvitation: (b: { email: string; role: Role; workspace_id?: string }) =>
    request<CreatedInvitation>("/firm/invitations", { method: "POST", body: b }),
  invitations: () => request<PendingInvitation[]>("/firm/invitations"),
  ops: () => request<FirmOps>("/firm/ops"),

  // Workspaces
  workspaces: () => request<Workspace[]>("/workspaces"),
  createWorkspace: (name: string) => request<Workspace>("/workspaces", { method: "POST", body: { name } }),
  workspace: (id: string) => request<WorkspaceDetail>(ws(id)),
  assign: (wsId: string, user_id: string) => request<unknown>(`${ws(wsId)}/assignments`, { method: "POST", body: { user_id } }),
  unassign: (wsId: string, userId: string) => request<void>(`${ws(wsId)}/assignments/${enc(userId)}`, { method: "DELETE" }),

  // Documents
  documents: (wsId: string) => request<DocumentSummary[]>(`${ws(wsId)}/documents`),
  upload: (wsId: string, files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f, f.name));
    return request<UploadResult>(`${ws(wsId)}/documents`, { method: "POST", form });
  },
  document: (wsId: string, docId: string) => request<DocumentDetail>(doc(wsId, docId)),
  pages: (wsId: string, docId: string) => request<PageInfo[]>(`${doc(wsId, docId)}/pages`),
  extraction: (wsId: string, docId: string) => request<ExtractionExport>(`${doc(wsId, docId)}/extraction`),
  retry: (wsId: string, docId: string) => request<unknown>(`${doc(wsId, docId)}/retry`, { method: "POST" }),
  deleteDocument: (wsId: string, docId: string) => request<void>(doc(wsId, docId), { method: "DELETE" }),

  // Chat
  sessions: (wsId: string) => request<ChatSession[]>(`${ws(wsId)}/chat/sessions`),
  createSession: (wsId: string, title?: string) =>
    request<ChatSession>(`${ws(wsId)}/chat/sessions`, { method: "POST", body: title ? { title } : {} }),
  messages: (wsId: string, sid: string) => request<ChatMessage[]>(`${ws(wsId)}/chat/sessions/${enc(sid)}/messages`),
  ask: (wsId: string, sid: string, b: { question: string; document_id?: string }) =>
    request<{ user_message: ChatMessage; assistant_message: ChatMessage & { answer: Answer } }>(
      `${ws(wsId)}/chat/sessions/${enc(sid)}/messages`, { method: "POST", body: b }),
};

/** Same-origin URLs used directly by <img>/<a>; served with cookie auth by the backend. */
export const urls = {
  pageImage: (wsId: string, docId: string, n: number) => `/api${doc(wsId, docId)}/pages/${n}/image`,
  original: (wsId: string, docId: string) => `/api${doc(wsId, docId)}/file`,
  exportJson: (wsId: string, docId: string) => `/api${doc(wsId, docId)}/export.json`,
};
