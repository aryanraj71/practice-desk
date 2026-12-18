import type { BBox } from "@/lib/types";

/** Deep link into the inspector: exact page + evidence highlight. */
export function evidenceHref(wsId: string, documentId: string, page: number, bbox: BBox | null): string {
  const q = new URLSearchParams({ page: String(page) });
  if (bbox && bbox.every((n) => Number.isFinite(n))) q.set("hl", bbox.map((n) => Math.round(n * 100) / 100).join(","));
  return `/w/${encodeURIComponent(wsId)}/documents/${encodeURIComponent(documentId)}?${q.toString()}`;
}
