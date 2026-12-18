import { Badge } from "@/components/ui/badge";
import type { DocumentSummary } from "@/lib/types";
import { humanize } from "@/lib/utils";

export function StatusBadge({ doc }: { doc: Pick<DocumentSummary, "status" | "stage" | "failed_stage"> }) {
  switch (doc.status) {
    case "ready":
      return <Badge tone="ok" dot>Ready</Badge>;
    case "queued":
      return <Badge tone="neutral" dot>Queued</Badge>;
    case "processing":
      return (
        <Badge tone="info">
          <span className="relative flex h-1.5 w-1.5" aria-hidden>
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-60" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-current" />
          </span>
          Processing{doc.stage ? ` · ${humanize(doc.stage)}` : ""}
        </Badge>
      );
    case "failed":
      return <Badge tone="danger" dot>Failed{doc.failed_stage ? ` · ${humanize(doc.failed_stage)}` : ""}</Badge>;
    default:
      return <Badge>{humanize(doc.status)}</Badge>;
  }
}
