"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, ChevronLeft, ChevronRight, Copy, Download, FileJson, FileSearch, Loader2, RotateCw, XCircle } from "lucide-react";
import { ApiError, urls } from "@/lib/api";
import type { BBox, DocumentDetail } from "@/lib/types";
import { useDocument, useExtraction, usePages, useRetry } from "../hooks";
import { StatusBadge } from "../status-badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState, errorMessage } from "@/components/ui/states";
import { SegmentList, SegmentTrigger, Tabs, TabsContent } from "@/components/ui/tabs";
import { Tooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";
import { DOC_TYPE_LABEL, cn, formatBytes, humanize, parseBBox } from "@/lib/utils";
import { PageViewer } from "./page-viewer";
import { LAYER_META, bboxParam, buildOverlays, type Layer } from "./overlays";
import { StructuredPanel } from "./structured-panel";
import { JsonPanel, PartiesPanel, ReviewPanel, TimelinePanel, TranscriptionPanel } from "./side-panels";

function hasExtraction(d: DocumentDetail) {
  if (d.status === "ready") return true;
  if (d.status === "failed") return d.failed_stage === "indexing";
  if (d.status === "processing") return d.stage === "indexing";
  return false;
}

export function DocumentInspector() {
  const { ws, doc: docId } = useParams<{ ws: string; doc: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const toast = useToast();

  const docQ = useDocument(ws, docId);
  const d = docQ.data;
  const extracted = !!d && hasExtraction(d);
  const pagesQ = usePages(ws, docId, extracted);
  const xQ = useExtraction(ws, docId, extracted);
  const retry = useRetry(ws);

  const [layers, setLayers] = useState<Set<Layer>>(new Set(["line_items", "fields", "warnings", "handwriting"]));
  const [tab, setTab] = useState("structured");

  const pages = pagesQ.data ?? [];
  const pageCount = pages.length || d?.page_count || 0;
  const rawPage = Number(search.get("page") || "1");
  const pageNo = Number.isInteger(rawPage) && rawPage >= 1 && (pageCount === 0 || rawPage <= pageCount) ? rawPage : 1;
  const highlight = parseBBox(search.get("hl"));
  const page = pages.find((p) => p.page_no === pageNo);
  const overlays = useMemo(() => buildOverlays(xQ.data), [xQ.data]);

  const go = (n: number, bbox: BBox | null = null) => {
    const q = new URLSearchParams({ page: String(n) });
    if (bbox) q.set("hl", bboxParam(bbox));
    router.replace(`${pathname}?${q.toString()}`, { scroll: false });
  };

  if (docQ.isPending) {
    return <div className="space-y-3 px-6 py-5"><Skeleton className="h-6 w-80" /><Skeleton className="h-3.5 w-[480px]" /><Skeleton className="mt-6 h-[60vh] w-full" /></div>;
  }
  if (docQ.isError) {
    if (docQ.error instanceof ApiError && (docQ.error.status === 404 || docQ.error.status === 422)) {
      return <EmptyState className="py-24" icon={FileSearch} title="This document doesn't exist or you don't have access" action={<Link href={`/w/${ws}`} className="text-sm font-medium text-accent hover:underline">Back to documents</Link>} />;
    }
    return <ErrorState className="py-24" error={docQ.error} onRetry={() => void docQ.refetch()} />;
  }
  const doc = docQ.data;

  return (
    <div className="flex h-full flex-col">
      {/* Header */}
      <div className="border-b px-5 py-3">
        <div className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3">
            <Link href={`/w/${ws}`} className={cn(buttonVariants({ variant: "ghost", size: "icon-sm" }), "mt-0.5")} aria-label="Back to documents"><ArrowLeft /></Link>
            <div className="min-w-0">
              <div className="flex min-w-0 items-center gap-2">
                <h1 className="truncate text-lg font-semibold tracking-tight">{doc.filename}</h1>
                <StatusBadge doc={doc} />
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
                <span>{doc.doc_type ? DOC_TYPE_LABEL[doc.doc_type] ?? humanize(doc.doc_type) : "Type pending"}</span>
                <span className="tnum">{doc.page_count ?? "—"} {doc.page_count === 1 ? "page" : "pages"}</span>
                <span className="tnum">{formatBytes(doc.size_bytes)}</span>
                <span>{doc.mime_type}</span>
                <Tooltip content={`SHA-256 ${doc.content_sha256}`}>
                  <button type="button" className="inline-flex items-center gap-1 font-mono hover:text-foreground" onClick={() => { void navigator.clipboard.writeText(doc.content_sha256).catch(() => {}); toast({ tone: "ok", title: "SHA-256 copied" }); }}>
                    sha256:{doc.content_sha256.slice(0, 12)}<Copy className="h-3 w-3" aria-hidden />
                  </button>
                </Tooltip>
                <span className="tnum">attempts {doc.attempts.extract}/{doc.attempts.index}</span>
              </div>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {doc.status === "failed" ? (
              <Button
                variant="primary"
                loading={retry.isPending}
                onClick={() => retry.mutate(doc.id, {
                  onSuccess: () => toast({ tone: "ok", title: "Retry queued", description: `Re-running ${doc.failed_stage ?? "the failed stage"}.` }),
                  onError: (e) => toast({ tone: "danger", title: "Couldn't retry", description: errorMessage(e) }),
                })}
              >
                <RotateCw /> Retry {doc.failed_stage ?? ""}
              </Button>
            ) : null}
            <a href={urls.original(ws, doc.id)} target="_blank" rel="noopener noreferrer" className={buttonVariants({ variant: "secondary" })}><Download /> Original</a>
            {extracted ? <a href={urls.exportJson(ws, doc.id)} className={buttonVariants({ variant: "secondary" })} download><FileJson /> Export JSON</a> : null}
          </div>
        </div>
        {doc.status === "failed" ? (
          <div className="mt-3 flex items-start gap-2 rounded-md border border-danger/25 bg-danger-soft px-3 py-2 text-sm" role="alert">
            <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden />
            <div>
              <p className="font-medium text-danger">{doc.failed_stage === "indexing" ? "Indexing failed" : "Extraction failed"}{doc.error_code ? <span className="ml-1.5 font-mono text-xs font-normal">{doc.error_code}</span> : null}</p>
              {doc.error_message ? <p className="text-foreground/80">{doc.error_message}</p> : null}
              {doc.failed_stage === "indexing" ? <p className="text-xs text-muted-foreground">Extracted data below is intact; retry re-runs indexing only.</p> : null}
            </div>
          </div>
        ) : null}
      </div>

      {/* Body */}
      <div className="flex min-h-0 flex-1">
        {/* Thumbnails */}
        <nav className="w-[104px] shrink-0 overflow-y-auto border-r bg-subtle p-2.5 scroll-thin" aria-label="Pages">
          {extracted && pagesQ.isPending ? (
            <div className="space-y-2.5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-[110px] w-full" />)}</div>
          ) : pages.length === 0 ? null : (
            <ol className="space-y-2.5">
              {pages.map((p) => (
                <li key={p.page_no}>
                  <button
                    type="button"
                    onClick={() => go(p.page_no)}
                    aria-current={p.page_no === pageNo ? "page" : undefined}
                    className={cn("block w-full rounded-md p-1 text-center transition-colors", p.page_no === pageNo ? "bg-background ring-2 ring-accent" : "hover:bg-background")}
                  >
                    <span className="block overflow-hidden rounded-sm border bg-background" style={{ aspectRatio: `${p.width || 1} / ${p.height || 1}` }}>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      {p.image_url ? <img src={urls.pageImage(ws, doc.id, p.page_no)} alt="" loading="lazy" className="h-full w-full object-cover" /> : null}
                    </span>
                    <span className="mt-1 block text-2xs text-muted-foreground tnum">{p.page_no}</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </nav>

        {/* Viewer */}
        <section className="flex min-w-0 flex-1 flex-col bg-muted/60" aria-label="Page viewer">
          <div className="flex h-10 shrink-0 items-center justify-between gap-3 border-b bg-background px-3">
            <div className="flex items-center gap-1">
              <Button variant="ghost" size="icon-sm" aria-label="Previous page" disabled={pageNo <= 1} onClick={() => go(pageNo - 1)}><ChevronLeft /></Button>
              <span className="text-xs tnum">Page {pageNo} of {pageCount || "—"}</span>
              <Button variant="ghost" size="icon-sm" aria-label="Next page" disabled={!pageCount || pageNo >= pageCount} onClick={() => go(pageNo + 1)}><ChevronRight /></Button>
              {highlight ? <Button variant="ghost" size="sm" onClick={() => go(pageNo)} className="ml-1">Clear highlight</Button> : null}
            </div>
            <fieldset className="flex items-center gap-3">
              <legend className="sr-only">Overlay layers</legend>
              {(Object.keys(LAYER_META) as Layer[]).map((l) => (
                <label key={l} className="flex cursor-pointer select-none items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 accent-[hsl(var(--accent))]"
                    checked={layers.has(l)}
                    onChange={() => setLayers((s) => { const n = new Set(s); if (n.has(l)) n.delete(l); else n.add(l); return n; })}
                  />
                  <span className={cn("h-2 w-2 rounded-sm", LAYER_META[l].swatch)} aria-hidden />
                  {LAYER_META[l].label}
                </label>
              ))}
            </fieldset>
          </div>
          <div className="min-h-0 flex-1">
            {!extracted ? (
              <div className="flex h-full items-center justify-center">
                {doc.status === "failed" ? (
                  <EmptyState icon={XCircle} title="No pages to show" description="Extraction did not complete for this file. Retry, or download the original to inspect it." />
                ) : (
                  <div className="text-center">
                    <Loader2 className="mx-auto h-5 w-5 animate-spin text-muted-foreground" aria-hidden />
                    <p className="mt-2 text-sm font-medium">{doc.status === "queued" ? "Waiting in queue" : `Processing · ${humanize(doc.stage)}`}</p>
                    <p className="text-xs text-muted-foreground">This page updates automatically.</p>
                  </div>
                )}
              </div>
            ) : pagesQ.isError ? (
              <ErrorState error={pagesQ.error} onRetry={() => void pagesQ.refetch()} />
            ) : page ? (
              <PageViewer
                key={page.page_no}
                src={page.image_url ? urls.pageImage(ws, doc.id, page.page_no) : null}
                page={page}
                overlays={overlays}
                layers={layers}
                highlight={highlight}
                onSelectBox={(b) => go(page.page_no, b)}
              />
            ) : pagesQ.isPending ? (
              <div className="flex h-full items-center justify-center"><Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-label="Loading page" /></div>
            ) : (
              <EmptyState title="Page not available" />
            )}
          </div>
        </section>

        {/* Right panel */}
        <aside className="flex w-[480px] shrink-0 flex-col border-l xl:w-[540px]" aria-label="Extracted data">
          <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
            <SegmentList>
              <SegmentTrigger value="structured">Structured</SegmentTrigger>
              <SegmentTrigger value="parties">Parties</SegmentTrigger>
              <SegmentTrigger value="text">Transcription</SegmentTrigger>
              <SegmentTrigger value="review">
                Review
                {xQ.data && xQ.data.warnings.length > 0 ? <span className="rounded bg-warn-soft px-1 text-2xs text-warn tnum">{xQ.data.warnings.length}</span> : null}
              </SegmentTrigger>
              <SegmentTrigger value="json">Raw JSON</SegmentTrigger>
              <SegmentTrigger value="timeline">Timeline</SegmentTrigger>
            </SegmentList>
            <div className="min-h-0 flex-1 overflow-y-auto scroll-thin">
              <TabsContent value="timeline"><TimelinePanel events={doc.events ?? []} /></TabsContent>
              {tab !== "timeline" ? (
                !extracted ? (
                  <EmptyState title="Extracted data not available yet" description={doc.status === "failed" ? "Extraction failed before producing data." : "It will appear here once extraction finishes."} />
                ) : xQ.isPending ? (
                  <div className="space-y-3 p-4">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-4 w-full" />)}</div>
                ) : xQ.isError ? (
                  <ErrorState error={xQ.error} onRetry={() => void xQ.refetch()} />
                ) : (
                  <>
                    <TabsContent value="structured"><StructuredPanel x={xQ.data} onLocate={go} /></TabsContent>
                    <TabsContent value="parties"><PartiesPanel x={xQ.data} onLocate={go} /></TabsContent>
                    <TabsContent value="text"><TranscriptionPanel pages={pages.length ? pages : xQ.data.pages} current={pageNo} onPage={(n) => go(n)} /></TabsContent>
                    <TabsContent value="review"><ReviewPanel x={xQ.data} onLocate={go} /></TabsContent>
                    <TabsContent value="json"><JsonPanel x={xQ.data} downloadHref={urls.exportJson(ws, doc.id)} /></TabsContent>
                  </>
                )
              ) : null}
            </div>
          </Tabs>
        </aside>
      </div>
    </div>
  );
}
