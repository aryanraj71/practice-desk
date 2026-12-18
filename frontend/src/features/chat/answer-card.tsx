"use client";

import Link from "next/link";
import { AlertTriangle, ArrowUpRight, Building2, Factory, Receipt, SearchX, ShoppingCart, Truck, User } from "lucide-react";
import type { Answer, AnswerFact } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Tooltip } from "@/components/ui/tooltip";
import { PARTY_ROLE_LABEL, cn, humanize } from "@/lib/utils";
import { AnswerText } from "./answer-text";
import { evidenceHref } from "./citation-link";

const NOT_FOUND = "Not found in the indexed documents";

const ROLE_ICON: Record<string, typeof User> = {
  seller: Building2, buyer: ShoppingCart, manufacturer: Factory, gst_registrant: Receipt, consignee: Truck, carrier: Truck,
};

function FactCard({ f, wsId, onCite }: { f: AnswerFact; wsId: string; onCite: (n: number) => void }) {
  const Icon = ROLE_ICON[f.role] ?? User;
  return (
    <div className="rounded-lg border bg-background p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
          <Icon className="h-3.5 w-3.5" aria-hidden />{PARTY_ROLE_LABEL[f.role] ?? humanize(f.role)}
        </span>
        {f.citation_n != null ? (
          <button type="button" onClick={() => onCite(f.citation_n!)} className="rounded bg-accent-soft px-1 text-2xs font-semibold text-accent ring-1 ring-inset ring-accent/25 hover:bg-accent hover:text-accent-foreground tnum" aria-label={`Show source ${f.citation_n}`}>
            {f.citation_n}
          </button>
        ) : null}
      </div>
      <p className="mt-1.5 text-sm font-medium leading-5">{f.name ?? <span className="text-muted-foreground">Name not printed</span>}</p>
      <dl className="mt-1 text-xs">
        <div className="flex gap-1.5">
          <dt className="text-muted-foreground">GSTIN</dt>
          <dd className={cn("font-mono", !f.gstin && "text-muted-foreground")}>{f.gstin ?? "not printed on this document"}</dd>
        </div>
      </dl>
      <Link href={evidenceHref(wsId, f.document_id, f.page_no, f.bbox)} className="mt-2 inline-flex max-w-full items-center gap-1 text-2xs text-muted-foreground hover:text-accent">
        <span className="truncate">{f.filename} · p.{f.page_no}</span><ArrowUpRight className="h-3 w-3 shrink-0" aria-hidden />
      </Link>
    </div>
  );
}

export function AnswerCard({ answer, wsId, activeN, onCite }: { answer: Answer; wsId: string; activeN: number | null; onCite: (n: number) => void }) {
  const validNs = new Set(answer.citations.map((c) => c.n));
  const notFound = answer.status === "not_found";
  const m = answer.meta;

  return (
    <div className="space-y-3">
      {notFound ? (
        <div className="flex items-start gap-3 rounded-lg border bg-subtle px-4 py-3">
          <SearchX className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          <div className="min-w-0">
            <p className="text-sm font-medium">{NOT_FOUND}</p>
            {answer.answer && answer.answer.trim() !== NOT_FOUND && answer.answer.trim() !== `${NOT_FOUND}.` ? (
              <p className="mt-1 whitespace-pre-wrap text-sm text-muted-foreground">{answer.answer}</p>
            ) : (
              <p className="mt-1 text-sm text-muted-foreground">No passage in this client&apos;s ready documents supports an answer. Try different wording, or check that the relevant document has finished processing.</p>
            )}
          </div>
        </div>
      ) : (
        <AnswerText text={answer.answer} validNs={validNs} activeN={activeN} onCite={onCite} />
      )}

      {answer.status === "partial" ? <Badge tone="warn">Partial answer</Badge> : null}

      {answer.facts.length > 0 ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-2">
          {answer.facts.map((f, i) => <FactCard key={`${f.document_id}-${f.role}-${i}`} f={f} wsId={wsId} onCite={onCite} />)}
        </div>
      ) : null}

      {answer.conflicts.length > 0 ? (
        <div className="rounded-lg border border-warn/30 bg-warn-soft px-4 py-3">
          <p className="flex items-center gap-1.5 text-sm font-medium text-warn"><AlertTriangle className="h-4 w-4" aria-hidden />Documents disagree</p>
          <ul className="mt-1.5 space-y-1">
            {answer.conflicts.map((c, i) => (
              <li key={i} className="text-sm text-foreground/90">
                {c.summary}{" "}
                {c.citation_ns.filter((n) => validNs.has(n)).map((n) => (
                  <button key={n} type="button" onClick={() => onCite(n)} className="mx-0.5 rounded bg-background px-1 text-2xs font-semibold text-accent ring-1 ring-inset ring-accent/25 tnum" aria-label={`Show source ${n}`}>{n}</button>
                ))}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {answer.unanswered.length > 0 ? (
        <div className="rounded-lg border bg-subtle px-4 py-2.5 text-sm">
          <p className="text-xs font-medium text-muted-foreground">Not found in the indexed documents</p>
          <ul className="mt-1 list-disc pl-5 text-muted-foreground">{answer.unanswered.map((u, i) => <li key={i}>{u}</li>)}</ul>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t pt-2 text-2xs text-muted-foreground">
        <Tooltip content={m.cache === "bypass" ? "Depends on conversation history, so the cache was skipped" : m.cache === "hit" ? "Served from the answer cache for this index version" : "Computed fresh and cached"}>
          <span className="inline-flex items-center gap-1">cache <Badge tone={m.cache === "hit" ? "ok" : m.cache === "bypass" ? "warn" : "neutral"} className="font-mono">{m.cache}</Badge></span>
        </Tooltip>
        <span>index <span className="font-mono text-foreground/80">v{m.index_version}</span></span>
        <span>model <span className="font-mono text-foreground/80">{m.model}</span></span>
        <span>scope <span className="text-foreground/80">{m.scope === "document" ? "single document" : "all ready documents"}</span></span>
        <span className="tnum">retrieval {Math.round(m.retrieval_ms)} ms · total {Math.round(m.total_ms)} ms</span>
        <span className="ml-auto">{answer.citations.length} source{answer.citations.length === 1 ? "" : "s"}</span>
      </div>
    </div>
  );
}
