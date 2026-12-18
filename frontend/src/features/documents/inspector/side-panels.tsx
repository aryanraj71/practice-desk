"use client";

import { useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Info, PenLine, ShieldAlert, Users } from "lucide-react";
import type { BBox, DocumentEvent, ExtractionExport, ExtractionWarning, PageInfo } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/states";
import { PARTY_ROLE_LABEL, cn, formatTime, formatDate, humanize } from "@/lib/utils";
import { Confidence, FieldStatusChip, FieldValue, LocateButton } from "./field-bits";

type Locate = (page: number, bbox: BBox | null) => void;

export function PartiesPanel({ x, onLocate }: { x: ExtractionExport; onLocate: Locate }) {
  const parties = x.data.parties;
  if (parties.length === 0) return <EmptyState icon={Users} title="No parties identified" description="No seller, buyer, manufacturer or registrant blocks were found." />;
  return (
    <ul className="space-y-2 p-4">
      {parties.map((p, i) => (
        <li key={i} className="rounded-lg border p-3">
          <div className="flex items-center justify-between">
            <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{PARTY_ROLE_LABEL[p.role] ?? humanize(p.role)}</span>
            <span className="text-2xs text-muted-foreground">{p.name?.source ? `page ${p.name.source.page}` : ""}</span>
          </div>
          <div className="mt-1.5 flex items-start justify-between gap-2">
            <p className="text-sm font-medium"><FieldValue field={p.name} /></p>
            <div className="flex shrink-0 items-center gap-1.5"><Confidence value={p.name?.confidence} /><LocateButton source={p.name?.source} onLocate={onLocate} /></div>
          </div>
          <div className="mt-1 flex items-center justify-between gap-2 text-xs">
            <span><span className="text-muted-foreground">GSTIN </span>{p.gstin && p.gstin.status !== "missing" ? <span className="font-mono"><FieldValue field={p.gstin} /></span> : <span className="text-muted-foreground">not printed for this party</span>}</span>
            <div className="flex shrink-0 items-center gap-1.5">{p.gstin ? <FieldStatusChip status={p.gstin.status} /> : null}<LocateButton source={p.gstin?.source} onLocate={onLocate} /></div>
          </div>
          {p.attributes && Object.keys(p.attributes).length > 0 ? (
            <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 border-t pt-2 text-xs">
              {Object.entries(p.attributes).map(([k, v]) => (
                <div key={k} className="contents"><dt className="text-muted-foreground">{humanize(k)}</dt><dd className="break-words">{typeof v === "string" || typeof v === "number" ? String(v) : JSON.stringify(v)}</dd></div>
              ))}
            </dl>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function TranscriptionPanel({ pages, current, onPage }: { pages: (PageInfo | ExtractionExport["pages"][number])[]; current: number; onPage: (n: number) => void }) {
  if (pages.length === 0) return <EmptyState title="No transcription yet" description="Text appears once extraction completes." />;
  return (
    <div className="space-y-4 p-4">
      {pages.map((p) => (
        <section key={p.page_no} className={cn("rounded-lg border", p.page_no === current && "border-accent/50")}>
          <div className="flex items-center justify-between border-b bg-subtle px-3 py-1.5">
            <button type="button" className="text-xs font-medium hover:text-accent" onClick={() => onPage(p.page_no)}>Page {p.page_no}</button>
            <span className="flex items-center gap-2 text-2xs text-muted-foreground">
              <span>{humanize(p.source)}</span>
              {p.ocr_confidence != null ? <span>OCR <Confidence value={p.ocr_confidence} /></span> : null}
              {p.rotation ? <span>rotated {p.rotation}°</span> : null}
            </span>
          </div>
          <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap break-words px-3 py-2 font-mono text-[12px] leading-5 scroll-thin">{p.transcription || <span className="text-muted-foreground">No text found on this page.</span>}</pre>
        </section>
      ))}
    </div>
  );
}

const SEV: Record<ExtractionWarning["severity"], { tone: "info" | "warn" | "danger"; Icon: typeof Info; label: string }> = {
  info: { tone: "info", Icon: Info, label: "Info" },
  warning: { tone: "warn", Icon: AlertTriangle, label: "Warning" },
  review: { tone: "danger", Icon: ShieldAlert, label: "Needs review" },
};

export function ReviewPanel({ x, onLocate }: { x: ExtractionExport; onLocate: Locate }) {
  const order = { review: 0, warning: 1, info: 2 } as const;
  const warnings = [...x.warnings].sort((a, b) => order[a.severity] - order[b.severity]);
  const hw = x.data.handwriting;
  if (warnings.length === 0 && hw.length === 0) return <EmptyState title="Nothing to review" description="No warnings were raised for this document." />;
  return (
    <div className="space-y-4 p-4">
      {warnings.length > 0 ? (
        <ul className="space-y-1.5">
          {warnings.map((w, i) => {
            const s = SEV[w.severity] ?? SEV.info;
            const clickable = !!w.source;
            return (
              <li key={i}>
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => w.source && onLocate(w.source.page, w.source.bbox)}
                  className="flex w-full items-start gap-2.5 rounded-lg border px-3 py-2 text-left enabled:hover:bg-subtle disabled:cursor-default"
                >
                  <s.Icon className={cn("mt-0.5 h-4 w-4 shrink-0", s.tone === "info" && "text-info", s.tone === "warn" && "text-warn", s.tone === "danger" && "text-danger")} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm">{w.message}</span>
                    <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-2xs text-muted-foreground">
                      <Badge tone={s.tone}>{s.label}</Badge>
                      <span className="font-mono">{w.code}</span>
                      {w.source ? <span>· page {w.source.page}{w.source.bbox ? " · click to locate" : ""}</span> : null}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
      {hw.length > 0 ? (
        <section>
          <h3 className="mb-1.5 flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground"><PenLine className="h-3.5 w-3.5" aria-hidden />Handwriting</h3>
          <ul className="space-y-1.5">
            {hw.map((h, i) => (
              <li key={i} className="flex items-start justify-between gap-2 rounded-lg border px-3 py-2">
                <span className="min-w-0 text-sm">{h.legible && h.text ? <span className="italic">“{h.text}”</span> : <span className="text-danger">Illegible{h.text ? ` (best guess: “${h.text}”)` : ""}</span>}</span>
                <span className="flex shrink-0 items-center gap-1.5"><Confidence value={h.confidence} /><LocateButton source={h.source} onLocate={onLocate} /></span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function JsonNode({ k, v, depth }: { k: string | null; v: unknown; depth: number }) {
  const [open, setOpen] = useState(depth < 2);
  const isObj = v !== null && typeof v === "object";
  const keyEl = k != null ? <span className="text-accent">{k}</span> : null;
  if (!isObj) {
    const cls = typeof v === "string" ? "text-ok" : typeof v === "number" ? "text-info" : "text-warn";
    return (
      <div className="pl-4">
        {keyEl}{keyEl ? ": " : null}<span className={cn(cls, "break-all")}>{JSON.stringify(v)}</span>
      </div>
    );
  }
  const entries = Array.isArray(v) ? v.map((x, i) => [String(i), x] as const) : Object.entries(v as Record<string, unknown>);
  const [o, c] = Array.isArray(v) ? ["[", "]"] : ["{", "}"];
  return (
    <div className={depth > 0 ? "pl-4" : ""}>
      <button type="button" onClick={() => setOpen((s) => !s)} className="-ml-4 inline-flex items-center hover:text-accent" aria-expanded={open}>
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        <span className="ml-1">{keyEl}{keyEl ? ": " : null}{o}{!open ? <span className="text-muted-foreground"> {entries.length} {Array.isArray(v) ? "items" : "keys"} </span> : null}{!open ? c : null}</span>
      </button>
      {open ? (
        <>
          {entries.map(([ck, cv]) => <JsonNode key={ck} k={Array.isArray(v) ? null : ck} v={cv} depth={depth + 1} />)}
          <div>{c}</div>
        </>
      ) : null}
    </div>
  );
}

export function JsonPanel({ x, downloadHref }: { x: ExtractionExport; downloadHref: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="p-4">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-xs text-muted-foreground">Exact export payload (schema {x.schema_version})</p>
        <div className="flex gap-2">
          <Button size="sm" onClick={async () => { await navigator.clipboard.writeText(JSON.stringify(x, null, 2)).catch(() => {}); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? "Copied" : "Copy"}</Button>
          <a href={downloadHref} className="inline-flex h-7 items-center rounded-md border px-2.5 text-xs font-medium shadow-xs hover:bg-muted">Download</a>
        </div>
      </div>
      <div className="overflow-x-auto rounded-lg border bg-subtle py-2 pl-5 pr-3 font-mono text-[12px] leading-5 scroll-thin">
        <JsonNode k={null} v={x} depth={0} />
      </div>
    </div>
  );
}

export function TimelinePanel({ events }: { events: DocumentEvent[] }) {
  if (events.length === 0) return <EmptyState title="No events yet" />;
  const sorted = [...events].sort((a, b) => a.created_at.localeCompare(b.created_at));
  return (
    <ol className="relative space-y-0 p-4">
      {sorted.map((e, i) => {
        const failed = /fail|dead|error/i.test(e.event);
        const done = /ready|succeed|complete|done/i.test(e.event);
        return (
          <li key={i} className="relative flex gap-3 pb-4 last:pb-0">
            {i < sorted.length - 1 ? <span className="absolute left-[5px] top-3 h-full w-px bg-border" aria-hidden /> : null}
            <span className={cn("relative mt-1.5 h-[11px] w-[11px] shrink-0 rounded-full border-2 bg-background", failed ? "border-danger" : done ? "border-ok" : "border-muted-foreground/50")} aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="text-sm">
                <span className={cn("font-medium", failed && "text-danger")}>{humanize(e.event)}</span>
                {e.stage ? <span className="text-muted-foreground"> · {humanize(e.stage)}</span> : null}
                {e.attempt ? <span className="text-muted-foreground"> · attempt {e.attempt}</span> : null}
              </p>
              {e.message ? <p className="mt-0.5 break-words text-xs text-muted-foreground">{e.message}</p> : null}
              <p className="mt-0.5 text-2xs text-muted-foreground tnum">{formatDate(e.created_at)} {formatTime(e.created_at)}</p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
