import type { BBox, ExtractionExport, Field, Source } from "@/lib/types";

export type Layer = "line_items" | "fields" | "warnings" | "handwriting";

export interface Overlay {
  id: string;
  layer: Layer | "highlight";
  page: number;
  bbox: BBox;
  label: string;
}

export const LAYER_META: Record<Layer, { label: string; cls: string; swatch: string }> = {
  line_items: { label: "Line items", cls: "border-info/70 bg-info/10", swatch: "bg-info" },
  fields: { label: "Fields", cls: "border-accent/70 bg-accent/10", swatch: "bg-accent" },
  warnings: { label: "Warnings", cls: "border-danger/80 bg-danger/10", swatch: "bg-danger" },
  handwriting: { label: "Handwriting", cls: "border-warn/80 bg-warn/15 border-dashed", swatch: "bg-warn" },
};

const validBox = (b: unknown): b is BBox =>
  Array.isArray(b) && b.length === 4 && b.every((n) => typeof n === "number" && Number.isFinite(n));

function push(out: Overlay[], id: string, layer: Layer, src: Source | null | undefined, label: string) {
  if (src && validBox(src.bbox)) out.push({ id, layer, page: src.page, bbox: src.bbox, label });
}

export function buildOverlays(x: ExtractionExport | undefined): Overlay[] {
  if (!x) return [];
  const out: Overlay[] = [];
  const inv = x.data.invoice;
  if (inv) {
    const header: [string, Field | undefined][] = [
      ["Vendor", inv.vendor], ["Invoice number", inv.invoice_number], ["Date", inv.date], ["Currency", inv.currency],
      ["Bill to", inv.bill_to], ["Original invoice", inv.original_invoice_ref],
      ["Subtotal", inv.totals?.subtotal], ["Tax", inv.totals?.tax], ["Total", inv.totals?.total],
    ];
    header.forEach(([label, f]) => push(out, `f-${label}`, "fields", f?.source, label));
    inv.line_items.forEach((li) => push(out, `li-${li.row}`, "line_items", li.source, `Row ${li.row}`));
  }
  x.data.parties.forEach((p, i) => {
    push(out, `p-${i}-name`, "fields", p.name?.source, `${p.role} name`);
    push(out, `p-${i}-gstin`, "fields", p.gstin?.source, `${p.role} GSTIN`);
  });
  x.warnings.forEach((w, i) => push(out, `w-${i}`, "warnings", w.source, w.message));
  x.data.handwriting.forEach((h, i) => push(out, `h-${i}`, "handwriting", h.source, h.text ?? "Illegible handwriting"));
  return out;
}

export function bboxParam(b: BBox) {
  return b.map((n) => Math.round(n * 100) / 100).join(",");
}
