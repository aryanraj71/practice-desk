"use client";

import { useCallback, useRef, useState, type DragEvent } from "react";
import { CheckCircle2, CircleSlash, Copy, UploadCloud, X } from "lucide-react";
import Link from "next/link";
import { useUpload } from "./hooks";
import type { UploadItem, WorkspaceLimits } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { InlineError } from "@/components/ui/states";
import { cn, formatBytes } from "@/lib/utils";

const ACCEPT = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg";

export function UploadZone({ wsId, limits, pdfCount }: { wsId: string; limits: Required<Pick<WorkspaceLimits, "max_pdfs_per_workspace" | "max_upload_bytes" | "max_files_per_batch">>; pdfCount: number }) {
  const upload = useUpload(wsId);
  const inputRef = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [results, setResults] = useState<UploadItem[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);

  const send = useCallback(async (files: File[]) => {
    if (files.length === 0) return;
    setError(null);
    setResults([]);
    // Respect the server's per-batch cap by splitting client-side; the server still validates every file.
    const size = Math.max(1, limits.max_files_per_batch);
    const batches: File[][] = [];
    for (let i = 0; i < files.length; i += size) batches.push(files.slice(i, i + size));
    setProgress({ done: 0, total: files.length });
    const all: UploadItem[] = [];
    try {
      for (const b of batches) {
        const res = await upload.mutateAsync(b);
        all.push(...res.items);
        setResults([...all]);
        setProgress((p) => (p ? { ...p, done: p.done + b.length } : p));
      }
    } catch (e) {
      setError(e);
    } finally {
      setProgress(null);
    }
  }, [limits.max_files_per_batch, upload]);

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    void send(Array.from(e.dataTransfer.files));
  };

  const accepted = results.filter((r) => r.outcome === "accepted").length;
  const dup = results.filter((r) => r.outcome === "duplicate").length;
  const rej = results.filter((r) => r.outcome === "rejected").length;
  const busy = progress !== null;

  return (
    <div className="space-y-3">
      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={onDrop}
        className={cn(
          "flex items-center gap-4 rounded-lg border border-dashed px-5 py-4 transition-colors",
          drag ? "border-accent bg-accent-soft" : "border-input bg-subtle",
        )}
      >
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border bg-background text-muted-foreground">
          <UploadCloud className="h-4 w-4" aria-hidden />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">{busy ? `Uploading ${progress.done} of ${progress.total}…` : "Drop PDFs, PNGs or JPEGs here"}</p>
          <p className="text-xs text-muted-foreground">
            Up to {formatBytes(limits.max_upload_bytes)} per file · {limits.max_files_per_batch} files per batch · PDFs{" "}
            <span className={cn("tnum", pdfCount >= limits.max_pdfs_per_workspace && "font-medium text-danger")}>{pdfCount} of {limits.max_pdfs_per_workspace}</span> used. Duplicates are detected by content.
          </p>
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          id="file-input"
          onChange={(e) => { const files = Array.from(e.target.files ?? []); e.target.value = ""; void send(files); }}
        />
        <Button variant="primary" onClick={() => inputRef.current?.click()} loading={busy}>Choose files</Button>
      </div>

      <InlineError error={error} />

      {results.length > 0 ? (
        <div className="rounded-lg border">
          <div className="flex items-center justify-between border-b px-4 py-2">
            <p className="text-xs">
              <span className="font-medium">Upload results</span>
              <span className="ml-2 text-muted-foreground">{accepted} accepted · {dup} duplicate · {rej} rejected</span>
            </p>
            <Button variant="ghost" size="icon-sm" onClick={() => setResults([])} aria-label="Dismiss upload results"><X /></Button>
          </div>
          <ul className="max-h-56 divide-y overflow-y-auto scroll-thin">
            {results.map((r, i) => (
              <li key={`${r.filename}-${i}`} className="flex items-center gap-3 px-4 py-2 text-sm">
                {r.outcome === "accepted" ? <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" aria-label="Accepted" />
                  : r.outcome === "duplicate" ? <Copy className="h-4 w-4 shrink-0 text-warn" aria-label="Duplicate" />
                  : <CircleSlash className="h-4 w-4 shrink-0 text-danger" aria-label="Rejected" />}
                <span className="min-w-0 flex-1 truncate">{r.filename}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {r.outcome === "accepted" ? "Queued for processing"
                    : r.outcome === "duplicate" ? (
                      <>Already uploaded{r.document_id ? <> · <Link className="text-accent hover:underline" href={`/w/${wsId}/documents/${r.document_id}`}>open existing</Link></> : null}</>
                    ) : (r.error?.message ?? "Rejected")}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
