import { cn } from "@/lib/utils";

/** Wordmark: a simple ledger glyph + name. Pure SVG, no external assets. */
export function Logo({ className, compact }: { className?: string; compact?: boolean }) {
  return (
    <span className={cn("inline-flex items-center gap-2 font-semibold tracking-tight", className)}>
      <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden className="shrink-0">
        <rect x="1" y="1" width="18" height="18" rx="5" className="fill-accent" />
        <path d="M6 6.5h8M6 10h8M6 13.5h5" stroke="white" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      {compact ? null : <span>Practice Desk</span>}
    </span>
  );
}
