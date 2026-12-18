// Every workspace-scoped key starts with ["ws", wsId] so switching clients never reuses cached data.
export const qk = {
  me: ["me"] as const,
  firm: (firmId: string) => ["firm", firmId] as const,
  members: (firmId: string) => ["firm", firmId, "members"] as const,
  invitations: (firmId: string) => ["firm", firmId, "invitations"] as const,
  ops: (firmId: string) => ["firm", firmId, "ops"] as const,
  workspaces: (firmId: string) => ["firm", firmId, "workspaces"] as const,
  workspace: (wsId: string) => ["ws", wsId] as const,
  documents: (wsId: string) => ["ws", wsId, "documents"] as const,
  document: (wsId: string, docId: string) => ["ws", wsId, "doc", docId] as const,
  pages: (wsId: string, docId: string) => ["ws", wsId, "doc", docId, "pages"] as const,
  extraction: (wsId: string, docId: string) => ["ws", wsId, "doc", docId, "extraction"] as const,
  sessions: (wsId: string) => ["ws", wsId, "chat", "sessions"] as const,
  messages: (wsId: string, sid: string) => ["ws", wsId, "chat", "session", sid, "messages"] as const,
  invitation: (token: string) => ["invitation", token] as const,
};
