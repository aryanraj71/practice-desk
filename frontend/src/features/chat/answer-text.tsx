"use client";

import { Fragment } from "react";
import { cn } from "@/lib/utils";

/**
 * Renders plain answer text, turning [n] markers into citation buttons.
 * Text is never interpreted as HTML: React escapes every string segment.
 */
export function AnswerText({ text, validNs, activeN, onCite }: { text: string; validNs: Set<number>; activeN: number | null; onCite: (n: number) => void }) {
  const parts: React.ReactNode[] = [];
  const re = /\[(\d{1,3})\]/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text)) !== null) {
    const n = Number(m[1]);
    if (m.index > last) parts.push(<Fragment key={`t${i++}`}>{text.slice(last, m.index)}</Fragment>);
    if (validNs.has(n)) {
      parts.push(
        <button
          key={`c${i++}`}
          type="button"
          onClick={() => onCite(n)}
          className={cn(
            "mx-0.5 inline-flex h-[18px] min-w-[18px] -translate-y-px items-center justify-center rounded px-1 align-middle text-2xs font-semibold tnum ring-1 ring-inset transition-colors",
            activeN === n ? "bg-accent text-accent-foreground ring-accent" : "bg-accent-soft text-accent ring-accent/25 hover:bg-accent hover:text-accent-foreground",
          )}
          aria-label={`Show source ${n}`}
        >
          {n}
        </button>,
      );
    } else {
      // Unknown marker: show literally, never as a link.
      parts.push(<Fragment key={`u${i++}`}>{m[0]}</Fragment>);
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(<Fragment key={`t${i++}`}>{text.slice(last)}</Fragment>);
  return <p className="whitespace-pre-wrap text-sm leading-6">{parts}</p>;
}

/** Shows `quote` highlighted inside `context` when it occurs there; otherwise quote then context. */
export function QuoteInContext({ quote, context }: { quote: string; context: string | null }) {
  const q = quote.trim();
  if (context && q) {
    const idx = context.toLowerCase().indexOf(q.toLowerCase());
    if (idx >= 0) {
      return (
        <p className="whitespace-pre-wrap text-xs leading-5 text-muted-foreground">
          {context.slice(0, idx)}
          <mark className="rounded-sm bg-warn-soft px-0.5 text-foreground ring-1 ring-inset ring-warn/30">{context.slice(idx, idx + q.length)}</mark>
          {context.slice(idx + q.length)}
        </p>
      );
    }
  }
  return (
    <div className="space-y-1.5">
      <p className="whitespace-pre-wrap text-xs leading-5"><mark className="rounded-sm bg-warn-soft px-0.5 text-foreground ring-1 ring-inset ring-warn/30">{q}</mark></p>
      {context ? <p className="line-clamp-4 whitespace-pre-wrap text-xs leading-5 text-muted-foreground">{context}</p> : null}
    </div>
  );
}
