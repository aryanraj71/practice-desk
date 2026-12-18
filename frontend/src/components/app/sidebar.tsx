"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { Activity, FolderOpen, Users } from "lucide-react";
import { useMe } from "@/features/auth/session";
import { useWorkspaces } from "@/features/workspaces/hooks";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip } from "@/components/ui/tooltip";
import { cn, isAdminRole } from "@/lib/utils";
import { FirmSwitcher } from "./firm-switcher";
import { Logo } from "./logo";

function NavItem({ href, icon: Icon, label, active }: { href: string; icon: typeof Users; label: string; active: boolean }) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex h-9 items-center gap-2.5 rounded-md px-2 text-sm font-medium transition-colors",
        active ? "bg-accent-soft text-accent" : "text-muted-foreground hover:bg-muted hover:text-foreground",
      )}
    >
      <Icon className="h-4 w-4" aria-hidden />
      {label}
    </Link>
  );
}

export function Sidebar() {
  const me = useMe();
  const pathname = usePathname() || "";
  const params = useParams<{ ws?: string }>();
  const role = me.active_firm?.role;
  const admin = isAdminRole(role);
  const { data, isPending, isError } = useWorkspaces();

  return (
    <aside className="flex w-[248px] shrink-0 flex-col border-r bg-subtle" aria-label="Primary">
      <div className="flex h-14 items-center px-4">
        <Logo className="text-lg" />
      </div>
      <div className="px-3 pb-3">
        <FirmSwitcher />
      </div>

      <nav className="space-y-0.5 px-3" aria-label="Sections">
        {role !== "client" ? <NavItem href="/clients" icon={FolderOpen} label="Clients" active={pathname === "/clients"} /> : null}
        {admin ? <NavItem href="/team" icon={Users} label="Team" active={pathname.startsWith("/team")} /> : null}
        {admin ? <NavItem href="/ops" icon={Activity} label="Operations" active={pathname.startsWith("/ops")} /> : null}
      </nav>

      <div className="mt-5 flex items-center justify-between px-5 pb-1.5">
        <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Client workspaces</span>
        {data ? <span className="text-2xs text-muted-foreground tnum">{data.length}</span> : null}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-4 scroll-thin">
        {isPending ? (
          <div className="space-y-2 px-2 pt-1">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-3.5 w-full" />)}</div>
        ) : isError ? (
          <p className="px-2 text-xs text-muted-foreground">Couldn&apos;t load clients.</p>
        ) : data.length === 0 ? (
          <p className="px-2 text-xs text-muted-foreground">No client workspaces yet.</p>
        ) : (
          <ul className="space-y-px">
            {data.map((w) => {
              const active = params.ws === w.id;
              const c = w.document_counts;
              const busy = (c?.queued ?? 0) + (c?.processing ?? 0);
              return (
                <li key={w.id}>
                  <Link
                    href={`/w/${w.id}`}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "group flex h-8 items-center gap-2 rounded-md px-2 text-sm transition-colors",
                      active ? "bg-accent-soft font-medium text-accent" : "text-foreground/80 hover:bg-muted hover:text-foreground",
                    )}
                  >
                    <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", active ? "bg-accent" : "bg-muted-foreground/30")} aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{w.name}</span>
                    {busy > 0 ? (
                      <Tooltip content={`${busy} document${busy === 1 ? "" : "s"} processing`} side="right">
                        <span className="relative flex h-2 w-2" aria-label={`${busy} processing`}>
                          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-info/60" />
                          <span className="relative inline-flex h-2 w-2 rounded-full bg-info" />
                        </span>
                      </Tooltip>
                    ) : null}
                    {(c?.failed ?? 0) > 0 ? (
                      <Tooltip content={`${c!.failed} failed`} side="right">
                        <span className="h-2 w-2 rounded-full bg-danger" aria-label={`${c!.failed} failed`} />
                      </Tooltip>
                    ) : null}
                    <span className="text-2xs text-muted-foreground tnum">{c?.total ?? 0}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
