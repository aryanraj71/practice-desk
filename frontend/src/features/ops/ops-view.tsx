"use client";

import { AdminOnly } from "@/components/app/admin-only";
import { Card } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/misc";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { cn, formatDuration } from "@/lib/utils";
import { useFirm, useOps } from "./hooks";

function Tile({ label, value, hint, tone }: { label: string; value: string | number; hint?: string; tone?: "danger" | "warn" | "info" | "ok" }) {
  return (
    <Card className="p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("mt-1.5 text-2xl font-semibold tracking-tight tnum", tone === "danger" && "text-danger", tone === "warn" && "text-warn", tone === "info" && "text-info", tone === "ok" && "text-ok")}>{value}</p>
      {hint ? <p className="mt-1 text-2xs text-muted-foreground">{hint}</p> : null}
    </Card>
  );
}

export function OpsView() {
  return (
    <AdminOnly>
      <OpsInner />
    </AdminOnly>
  );
}

function OpsInner() {
  const ops = useOps();
  const firm = useFirm();
  const d = ops.data;

  return (
    <div className="mx-auto max-w-6xl px-8 py-7">
      <PageHeader title="Operations" description="Processing backlog for this practice only. Refreshes every 5 seconds." />
      {ops.isError ? (
        <Card><ErrorState error={ops.error} onRetry={() => void ops.refetch()} /></Card>
      ) : !d ? (
        <div className="grid grid-cols-4 gap-3">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-[92px] rounded-lg" />)}</div>
      ) : (
        <>
          <h2 className="mb-2 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Queue</h2>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Tile label="Queued jobs" value={d.queued} tone={d.queued > 0 ? "info" : undefined} />
            <Tile label="Running" value={d.running} tone={d.running > 0 ? "info" : undefined} />
            <Tile label="Failed (retrying)" value={d.failed} tone={d.failed > 0 ? "warn" : undefined} hint="Transient errors, will be retried with backoff" />
            <Tile label="Dead" value={d.dead} tone={d.dead > 0 ? "danger" : undefined} hint="Exhausted retries; document marked failed" />
          </div>
          <h2 className="mb-2 mt-6 text-2xs font-medium uppercase tracking-wide text-muted-foreground">Throughput</h2>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Tile label="Oldest queued job" value={formatDuration(d.oldest_queued_age_seconds)} tone={(d.oldest_queued_age_seconds ?? 0) > 300 ? "warn" : undefined} hint="Wait time of the oldest item" />
            <Tile label="Avg processing (24h)" value={formatDuration(d.avg_processing_seconds_24h)} />
            <Tile label="Documents ready" value={d.documents_ready} tone="ok" />
            <Tile label="Firm totals" value={firm.data ? `${firm.data.counts.workspaces} clients` : "—"} hint={firm.data ? `${firm.data.counts.members} members · ${firm.data.counts.documents} documents` : undefined} />
          </div>
        </>
      )}
    </div>
  );
}
