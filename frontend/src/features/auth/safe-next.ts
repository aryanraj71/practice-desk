/** Only allow same-origin relative paths as post-login redirect targets (no open redirects). */
export function safeNext(raw: string | null | undefined): string | null {
  if (!raw) return null;
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) return null;
  if (raw.startsWith("/login") || raw.startsWith("/signup")) return null;
  return raw;
}

export function homeFor(me: { active_firm: { id: string } | null; memberships: { firm_id: string; role: string; client_workspace_id: string | null }[] }): string {
  const m = me.memberships.find((x) => x.firm_id === me.active_firm?.id);
  if (m?.role === "client" && m.client_workspace_id) return `/w/${m.client_workspace_id}`;
  return "/clients";
}
