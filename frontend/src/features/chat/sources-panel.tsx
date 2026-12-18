"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { ArrowUpRight, BookOpen, X } from "lucide-react";
import type { Citation } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/states";
import { cn, humanize } from "@/lib/utils";
import { QuoteInContext } from "./answer-text";
import { evidenceHref } from "./citation-link";

export function SourcesPanel({ citations, wsId, activeN, onSelect, onClose }: { citations: Citation[]; wsId: string; activeN: number | null; onSelect: (n: number) => void; onClose: () => void }) {
  const refs = useRef<Record<number, HTMLLIElement | null>>({});
  useEffect(() => {
    if (activeN != null) refs.current[activeN]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [activeN]);

  return (
    <aside className="flex w-[380px] shrink-0 flex-col border-l bg-subtle" aria-label="Sources">
      <div className="flex h-11 items-center justify-between border-b px-4">
        <h2 className="text-sm font-semibold">Sources <span className="ml-1 text-xs font-normal text-muted-foreground tnum">{citations.length}</span></h2>
        <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close sources"><X /></Button>
      </div>
      {citations.length === 0 ? (
        <EmptyState icon={BookOpen} title="No sources" description="This answer didn't cite any passages." />
      ) : (
        <ol className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3 scroll-thin">
          {citations.map((c) => (
            <li
              key={c.n}
              ref={(el) => { refs.current[c.n] = el; }}
              className={cn("rounded-lg border bg-background p-3 transition-shadow", activeN === c.n && "ring-2 ring-accent")}
            >
              <button type="button" className="flex w-full items-start gap-2.5 text-left" onClick={() => onSelect(c.n)} aria-pressed={activeN === c.n}>
                <span className="mt-px inline-flex h-5 min-w-5 items-center justify-center rounded bg-accent-soft px-1 text-2xs font-semibold text-accent ring-1 ring-inset ring-accent/25 tnum">{c.n}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{c.filename}</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    Page {c.page_no}{c.section_path ? ` · ${c.section_path}` : ""} · {humanize(c.kind)}
                  </span>
                </span>
              </button>
              <div className="mt-2.5 border-l-2 border-warn/40 pl-3">
                <QuoteInContext quote={c.quote} context={c.context} />
              </div>
              <Link href={evidenceHref(wsId, c.document_id, c.page_no, c.bbox)} className="mt-2.5 inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline">
                Open page {c.page_no} with highlight <ArrowUpRight className="h-3 w-3" aria-hidden />
              </Link>
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}
