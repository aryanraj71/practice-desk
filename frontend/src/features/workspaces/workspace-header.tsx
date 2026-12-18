"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { FileText, MessageSquare, Users } from "lucide-react";
import { useMe } from "@/features/auth/session";
import { useWorkspace, useWorkspaces } from "./hooks";
import { cn } from "@/lib/utils";

export function WorkspaceHeader() {
  const { ws } = useParams<{ ws: string }>();
  const pathname = usePathname() || "";
  const me = useMe();
  const { data } = useWorkspace(ws);
  const { data: list } = useWorkspaces();
  const counts = list?.find((w) => w.id === ws)?.document_counts;
  const role = me.active_firm?.role;

  const tabs = [
    { href: `/w/${ws}`, label: "Documents", icon: FileText, active: pathname === `/w/${ws}`, count: counts?.total },
    { href: `/w/${ws}/chat`, label: "Chat", icon: MessageSquare, active: pathname.startsWith(`/w/${ws}/chat`) },
    ...(role !== "client" ? [{ href: `/w/${ws}/team`, label: "Team", icon: Users, active: pathname.startsWith(`/w/${ws}/team`), count: data?.members.length }] : []),
  ];

  return (
    <div className="border-b px-8 pt-6">
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0">
          <p className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Client workspace · {me.active_firm?.name}</p>
          <h1 className="mt-1 truncate text-2xl font-semibold tracking-tight">{data?.name ?? "\u00a0"}</h1>
        </div>
        {counts ? (
          <dl className="flex shrink-0 gap-6 text-right">
            {[
              ["Ready", counts.ready, ""],
              ["In progress", counts.processing + counts.queued, counts.processing + counts.queued > 0 ? "text-info" : ""],
              ["Failed", counts.failed, counts.failed > 0 ? "text-danger" : ""],
            ].map(([k, v, cls]) => (
              <div key={k as string}>
                <dt className="text-2xs text-muted-foreground">{k}</dt>
                <dd className={cn("text-lg font-semibold tnum", cls as string)}>{v}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </div>
      <nav className="mt-4 flex gap-5" aria-label="Workspace sections">
        {tabs.map((t) => (
          <Link
            key={t.href}
            href={t.href}
            aria-current={t.active ? "page" : undefined}
            className={cn(
              "-mb-px inline-flex h-9 items-center gap-1.5 border-b-2 text-sm font-medium transition-colors",
              t.active ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            <t.icon className="h-3.5 w-3.5" aria-hidden />
            {t.label}
            {t.count != null ? <span className="rounded bg-muted px-1 text-2xs text-muted-foreground tnum">{t.count}</span> : null}
          </Link>
        ))}
      </nav>
    </div>
  );
}
