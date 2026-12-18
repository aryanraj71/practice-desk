"use client";

import { Crosshair } from "lucide-react";
import type { BBox, Field, FieldStatus, Source } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Tooltip } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const STATUS_TONE: Record<FieldStatus, "ok" | "neutral" | "danger" | "warn"> = {
  present: "ok", missing: "neutral", illegible: "danger", ambiguous: "warn",
};

export function FieldStatusChip({ status }: { status: FieldStatus }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"} className="capitalize">{status}</Badge>;
}

export function Confidence({ value }: { value: number | null | undefined }) {
  if (value == null || !Number.isFinite(value)) return <span className="text-muted-foreground">—</span>;
  const pct = Math.round(value * 100);
  return (
    <span className={cn("tnum text-xs", pct < 60 ? "text-danger" : pct < 85 ? "text-warn" : "text-muted-foreground")} title="Extraction confidence">
      {pct}%
    </span>
  );
}

export function LocateButton({ source, onLocate, label = "Show on page" }: { source: Source | null | undefined; onLocate: (page: number, bbox: BBox | null) => void; label?: string }) {
  if (!source) return null;
  return (
    <Tooltip content={`${label} (p.${source.page})`}>
      <button type="button" onClick={() => onLocate(source.page, source.bbox)} className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-accent" aria-label={`${label}, page ${source.page}`}>
        <Crosshair className="h-3.5 w-3.5" />
      </button>
    </Tooltip>
  );
}

/** Renders a field value; missing is an em dash, which is visually distinct from a real 0. */
export function FieldValue({ field, format }: { field: Field | undefined; format?: (v: unknown) => string }) {
  if (!field || field.value == null || field.status === "missing") {
    if (field?.raw && field.status !== "missing") return <span className="italic text-warn" title="Raw text, not parsed">{field.raw}</span>;
    return <span className="text-muted-foreground" aria-label="missing">—</span>;
  }
  const text = format ? format(field.value) : String(field.value);
  return <span className={cn(field.status === "illegible" && "text-danger", field.status === "ambiguous" && "text-warn")}>{text}</span>;
}
