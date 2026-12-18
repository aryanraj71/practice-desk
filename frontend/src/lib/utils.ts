import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatBytes(n: number | null | undefined): string {
  if (n == null) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

const dtf = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric" });
const dttf = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
const tf = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function safeDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}
export const formatDate = (iso?: string | null) => { const d = safeDate(iso); return d ? dtf.format(d) : "—"; };
export const formatDateTime = (iso?: string | null) => { const d = safeDate(iso); return d ? dttf.format(d) : "—"; };
export const formatTime = (iso?: string | null) => { const d = safeDate(iso); return d ? tf.format(d) : "—"; };

export function relativeTime(iso?: string | null): string {
  const d = safeDate(iso);
  if (!d) return "—";
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)}d ago`;
  return formatDate(iso);
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.round((seconds % 3600) / 60)}m`;
}

const numFmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const qtyFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 4 });
export function formatAmount(v: unknown): string {
  if (typeof v === "number" && Number.isFinite(v)) return numFmt.format(v);
  if (typeof v === "string" && v.trim() !== "" && !Number.isNaN(Number(v))) return numFmt.format(Number(v));
  return v == null ? "—" : String(v);
}
export function formatQty(v: unknown): string {
  if (typeof v === "number" && Number.isFinite(v)) return qtyFmt.format(v);
  return v == null ? "—" : String(v);
}

export function initials(name: string | null | undefined): string {
  if (!name) return "?";
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() ?? "").join("") || "?";
}

export const ROLE_LABEL: Record<string, string> = {
  owner: "Owner", admin: "Admin", accountant: "Accountant", client: "Client",
};

export const PARTY_ROLE_LABEL: Record<string, string> = {
  seller: "Seller", buyer: "Buyer", consignee: "Consignee", manufacturer: "Manufacturer",
  gst_registrant: "GST registrant", counterparty: "Counterparty", carrier: "Carrier", client: "Client",
};

export const DOC_TYPE_LABEL: Record<string, string> = {
  invoice: "Invoice", credit_note: "Credit note", gst_registration: "GST registration", agreement: "Agreement",
  notice: "Notice", gst_register: "GST register", receiving_log: "Receiving log", other: "Other",
};

export function humanize(s: string | null | undefined): string {
  if (!s) return "—";
  const t = s.replace(/[_-]+/g, " ").trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** Parses "x0,y0,x1,y1" from a query string; returns null on anything malformed. */
export function parseBBox(s: string | null): [number, number, number, number] | null {
  if (!s) return null;
  const parts = s.split(",").map(Number);
  if (parts.length !== 4 || parts.some((n) => !Number.isFinite(n))) return null;
  return [parts[0], parts[1], parts[2], parts[3]];
}

export function isAdminRole(role: string | null | undefined) {
  return role === "owner" || role === "admin";
}
