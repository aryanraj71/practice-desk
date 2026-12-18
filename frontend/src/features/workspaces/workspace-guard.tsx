"use client";

import { Fragment, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ShieldQuestion } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useWorkspace } from "./hooks";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { Skeleton } from "@/components/ui/skeleton";

export function WorkspaceNotFound() {
  return (
    <EmptyState
      className="py-24"
      icon={ShieldQuestion}
      title="This client workspace doesn't exist or you don't have access"
      description="If you think you should be able to see it, ask a firm owner or admin to assign you."
      action={<Link href="/clients" className="text-sm font-medium text-accent hover:underline">Back to clients</Link>}
    />
  );
}

export function WorkspaceGuard({ children }: { children: ReactNode }) {
  const { ws } = useParams<{ ws: string }>();
  const q = useWorkspace(ws);

  if (q.isPending) {
    return (
      <div className="px-8 py-7">
        <Skeleton className="h-6 w-64" />
        <Skeleton className="mt-3 h-3.5 w-96" />
        <Skeleton className="mt-8 h-40 w-full" />
      </div>
    );
  }
  if (q.isError) {
    // 404 (and 403) render the same neutral message: never reveal whether a workspace exists.
    if (q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 403 || q.error.status === 422)) return <WorkspaceNotFound />;
    return <ErrorState error={q.error} onRetry={() => void q.refetch()} className="py-24" />;
  }
  // Keyed by workspace id: switching clients remounts everything below (no carried-over chat/UI state).
  return <Fragment key={ws}>{children}</Fragment>;
}
