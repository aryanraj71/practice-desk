"use client";

import { CheckCircle2, AlertOctagon, HelpCircle } from "lucide-react";
import type { BBox, ExtractionExport, Field, LineItem } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/states";
import { DOC_TYPE_LABEL, cn, formatAmount, formatQty, humanize } from "@/lib/utils";
import { Confidence, FieldStatusChip, FieldValue, LocateButton } from "./field-bits";

type Locate = (page: number, bbox: BBox | null) => void;

function HeaderRow({ label, field, onLocate, format }: { label: string; field: Field | undefined; onLocate: Locate; format?: (v: unknown) => string }) {
  return (
    <tr className="border-b last:border-0">
      <th scope="row" className="w-36 py-2 pr-3 text-left align-top text-xs font-normal text-muted-foreground">{label}</th>
      <td className="py-2 pr-2 align-top text-sm"><FieldValue field={field} format={format} /></td>
      <td className="w-[140px] py-2 align-top">
        <div className="flex items-center justify-end gap-2">
          {field ? <FieldStatusChip status={field.status} /> : <FieldStatusChip status="missing" />}
          <Confidence value={field?.status === "missing" ? null : field?.confidence} />
          <span className="w-[18px]"><LocateButton source={field?.source} onLocate={onLocate} /></span>
        </div>
      </td>
    </tr>
  );
}

function Cell({ f, numeric, format }: { f: Field | undefined; numeric?: boolean; format?: (v: unknown) => string }) {
  const flag = f && (f.status === "illegible" || f.status === "ambiguous");
  return (
    <td className={cn("px-2 py-1.5 align-top", numeric && "text-right tnum", flag && "bg-warn-soft")} title={flag ? `${humanize(f!.status)}${f!.raw ? `: “${f!.raw}”` : ""}` : undefined}>
      <FieldValue field={f} format={format} />
    </td>
  );
}

function LineItems({ items, onLocate }: { items: LineItem[]; onLocate: Locate }) {
  if (items.length === 0) return <p className="px-1 py-3 text-sm text-muted-foreground">No line items were extracted.</p>;
  const hasSku = items.some((i) => i.sku && i.sku.status !== "missing");
  const hasHsn = items.some((i) => i.hsn && i.hsn.status !== "missing");
  return (
    <div className="overflow-x-auto rounded-md border scroll-thin">
      <table className="w-full text-xs">
        <thead className="bg-subtle">
          <tr className="border-b text-2xs uppercase tracking-wide text-muted-foreground">
            <th className="px-2 py-1.5 text-right font-medium">#</th>
            {hasSku ? <th className="px-2 py-1.5 text-left font-medium">SKU</th> : null}
            <th className="px-2 py-1.5 text-left font-medium">Description</th>
            {hasHsn ? <th className="px-2 py-1.5 text-left font-medium">HSN</th> : null}
            <th className="px-2 py-1.5 text-right font-medium">Qty</th>
            <th className="px-2 py-1.5 text-left font-medium">Unit</th>
            <th className="px-2 py-1.5 text-right font-medium">Unit price</th>
            <th className="px-2 py-1.5 text-right font-medium">Tax</th>
            <th className="px-2 py-1.5 text-right font-medium">Amount</th>
            <th className="w-6" />
          </tr>
        </thead>
        <tbody className="divide-y">
          {items.map((li) => (
            <tr key={li.row} className="hover:bg-subtle">
              <td className="px-2 py-1.5 text-right align-top text-muted-foreground tnum">{li.row}</td>
              {hasSku ? <Cell f={li.sku} /> : null}
              <td className="min-w-[160px] px-2 py-1.5 align-top"><FieldValue field={li.description} /></td>
              {hasHsn ? <Cell f={li.hsn} /> : null}
              <Cell f={li.quantity} numeric format={formatQty} />
              <Cell f={li.unit} />
              <Cell f={li.unit_price} numeric format={formatAmount} />
              <Cell f={li.tax_rate} numeric format={(v) => (typeof v === "number" ? `${v}%` : String(v))} />
              <Cell f={li.amount} numeric format={formatAmount} />
              <td className="px-1 py-1 align-top"><LocateButton source={li.source} onLocate={onLocate} label={`Show row ${li.row}`} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Reconciliation({ x }: { x: NonNullable<ExtractionExport["data"]["invoice"]>["reconciliation"] }) {
  if (!x) return null;
  const tone = x.status === "match" ? "ok" : x.status === "mismatch" ? "danger" : "neutral";
  const Icon = x.status === "match" ? CheckCircle2 : x.status === "mismatch" ? AlertOctagon : HelpCircle;
  return (
    <div className={cn("rounded-lg border", x.status === "mismatch" && "border-danger/40 bg-danger-soft/40")}>
      <div className="flex items-center justify-between border-b px-3 py-2">
        <span className="flex items-center gap-1.5 text-sm font-semibold">
          <Icon className={cn("h-4 w-4", tone === "ok" && "text-ok", tone === "danger" && "text-danger", tone === "neutral" && "text-muted-foreground")} aria-hidden />
          Reconciliation
        </span>
        <Badge tone={tone}>{x.status === "match" ? "Totals match" : x.status === "mismatch" ? "Mismatch" : "Insufficient data"}</Badge>
      </div>
      <dl className="grid grid-cols-2 gap-px bg-border text-xs sm:grid-cols-4">
        {([
          ["Rows sum", x.rows_sum],
          ["Expected total", x.expected_total],
          ["Printed total", x.displayed_total],
          ["Difference", x.difference],
        ] as const).map(([k, v]) => (
          <div key={k} className="bg-background px-3 py-2">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className={cn("mt-0.5 text-sm font-medium tnum", k === "Difference" && x.status === "mismatch" && "text-danger")}>{v == null ? "—" : formatAmount(v)}</dd>
          </div>
        ))}
      </dl>
      {x.checks.length > 0 ? (
        <ul className="space-y-0.5 border-t px-3 py-2 text-xs text-muted-foreground">
          {x.checks.map((c, i) => <li key={i}>{c}</li>)}
        </ul>
      ) : null}
      <p className="border-t px-3 py-1.5 text-2xs text-muted-foreground">Figures are reported as printed and never auto-corrected.</p>
    </div>
  );
}

export function StructuredPanel({ x, onLocate }: { x: ExtractionExport; onLocate: Locate }) {
  const d = x.data;
  const inv = d.invoice;
  return (
    <div className="space-y-5 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="outline">{DOC_TYPE_LABEL[d.doc_type] ?? humanize(d.doc_type)}</Badge>
        {inv?.is_credit_note ? <Badge tone="warn">Credit note</Badge> : null}
        {d.title?.value ? <span className="truncate text-sm font-medium">{String(d.title.value)}</span> : null}
        <span className="ml-auto text-2xs text-muted-foreground">Extractor v{x.extractor_version} · schema {x.schema_version}</span>
      </div>

      {inv ? (
        <>
          <section>
            <h3 className="mb-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Header</h3>
            <table className="w-full"><tbody>
              <HeaderRow label="Vendor" field={inv.vendor} onLocate={onLocate} />
              <HeaderRow label="Invoice number" field={inv.invoice_number} onLocate={onLocate} />
              <HeaderRow label="Date" field={inv.date} onLocate={onLocate} />
              <HeaderRow label="Currency" field={inv.currency} onLocate={onLocate} />
              <HeaderRow label="Bill to" field={inv.bill_to} onLocate={onLocate} />
              {inv.is_credit_note || inv.original_invoice_ref?.status === "present" ? <HeaderRow label="Original invoice" field={inv.original_invoice_ref} onLocate={onLocate} /> : null}
            </tbody></table>
          </section>

          <section>
            <h3 className="mb-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Line items <span className="normal-case tracking-normal">· {inv.line_items.length}</span></h3>
            <LineItems items={inv.line_items} onLocate={onLocate} />
            <p className="mt-1 text-2xs text-muted-foreground">“—” means not printed on the document; it is never treated as zero.</p>
          </section>

          <section>
            <h3 className="mb-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Totals</h3>
            <table className="w-full"><tbody>
              <HeaderRow label="Subtotal" field={inv.totals.subtotal} onLocate={onLocate} format={formatAmount} />
              <HeaderRow label="Tax" field={inv.totals.tax} onLocate={onLocate} format={formatAmount} />
              {(inv.totals.other_charges ?? []).map((c, i) => <HeaderRow key={i} label={c.label} field={c.amount} onLocate={onLocate} format={formatAmount} />)}
              <HeaderRow label="Total (printed)" field={inv.totals.total} onLocate={onLocate} format={formatAmount} />
            </tbody></table>
          </section>

          <Reconciliation x={inv.reconciliation} />
        </>
      ) : (
        <EmptyState title="No invoice structure" description="This document isn't an invoice. See Parties, Transcription and tables below." className="py-6" />
      )}

      {d.tables.length > 0 ? (
        <section className="space-y-3">
          <h3 className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Tables</h3>
          {d.tables.map((t, ti) => (
            <div key={ti}>
              <p className="mb-1 text-xs text-muted-foreground">
                {t.title ?? `Table ${ti + 1}`} · page {t.page}{t.continued_from_previous_page ? " · continued from previous page" : ""}
              </p>
              <div className="overflow-x-auto rounded-md border scroll-thin">
                <table className="w-full text-xs">
                  <thead className="bg-subtle"><tr className="border-b">{t.header.map((h, i) => <th key={i} className="px-2 py-1.5 text-left font-medium text-muted-foreground">{h}</th>)}<th className="w-6" /></tr></thead>
                  <tbody className="divide-y">
                    {t.rows.map((r, ri) => (
                      <tr key={ri}>
                        {r.cells.map((c, ci) => <td key={ci} className="px-2 py-1.5 align-top">{c ?? <span className="text-muted-foreground">—</span>}</td>)}
                        <td className="px-1 py-1"><LocateButton source={r.source} onLocate={onLocate} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </section>
      ) : null}

      {d.sections.length > 0 ? (
        <section>
          <h3 className="mb-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Sections</h3>
          <ul className="divide-y rounded-md border text-sm">
            {d.sections.map((s, i) => (
              <li key={i} className="flex items-center justify-between gap-2 px-3 py-1.5">
                <span className="truncate">{s.heading}</span>
                <span className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">p.{s.page}<LocateButton source={s.source} onLocate={onLocate} /></span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
