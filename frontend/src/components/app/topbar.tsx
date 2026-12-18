"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { ChevronRight, LogOut } from "lucide-react";
import { useMe, useSession } from "@/features/auth/session";
import { useWorkspaces } from "@/features/workspaces/hooks";
import { qk } from "@/lib/query-keys";
import { Badge } from "@/components/ui/badge";
import { Avatar } from "@/components/ui/misc";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { ROLE_LABEL } from "@/lib/utils";

const SECTION: Record<string, string> = { "/clients": "Clients", "/team": "Team", "/ops": "Operations" };

export function Topbar() {
  const me = useMe();
  const { logout } = useSession();
  const pathname = usePathname() || "";
  const params = useParams<{ ws?: string; doc?: string }>();
  const { data: workspaces } = useWorkspaces();
  const firm = me.active_firm!;
  const ws = params.ws ? workspaces?.find((w) => w.id === params.ws) : undefined;
  // Subscribes to the inspector's cached document without triggering a second fetch.
  const { data: doc } = useQuery({
    queryKey: qk.document(params.ws ?? "-", params.doc ?? "-"),
    queryFn: () => api.document(params.ws!, params.doc!),
    enabled: false,
  });

  const crumbs: { label: string; href?: string; strong?: boolean }[] = [{ label: firm.name, href: firm.role === "client" ? undefined : "/clients" }];
  if (params.ws) {
    crumbs.push({ label: ws?.name ?? (workspaces ? "Unavailable" : "…"), href: `/w/${params.ws}`, strong: !params.doc });
    if (params.doc) crumbs.push({ label: doc?.filename ?? "Document", strong: true });
  } else {
    const section = Object.entries(SECTION).find(([p]) => pathname.startsWith(p));
    if (section) crumbs.push({ label: section[1], strong: true });
  }

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b px-5">
      <nav aria-label="Breadcrumb" className="min-w-0">
        <ol className="flex min-w-0 items-center gap-1.5 text-sm">
          {crumbs.map((c, i) => (
            <li key={i} className="flex min-w-0 items-center gap-1.5">
              {i > 0 ? <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground/60" aria-hidden /> : null}
              {i === 0 ? <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Firm</span> : null}
              {i === 1 && params.ws ? <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">Client</span> : null}
              {c.href && !c.strong ? (
                <Link href={c.href} className="truncate text-muted-foreground hover:text-foreground">{c.label}</Link>
              ) : (
                <span className={c.strong ? "truncate font-medium" : "truncate text-muted-foreground"} aria-current={c.strong ? "page" : undefined}>{c.label}</span>
              )}
            </li>
          ))}
        </ol>
      </nav>

      <Dropdown>
        <DropdownTrigger className="flex items-center gap-2 rounded-md px-1.5 py-1 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" aria-label="Account menu">
          <span className="hidden text-right sm:block">
            <span className="block text-xs font-medium leading-4">{me.user.full_name}</span>
          </span>
          <Badge tone={firm.role === "client" ? "warn" : firm.role === "accountant" ? "info" : "accent"}>{ROLE_LABEL[firm.role] ?? firm.role}</Badge>
          <Avatar name={me.user.full_name} />
        </DropdownTrigger>
        <DropdownContent align="end" className="w-60">
          <DropdownLabel className="normal-case tracking-normal">
            <span className="block text-sm font-medium text-foreground">{me.user.full_name}</span>
            <span className="block truncate text-xs font-normal">{me.user.email}</span>
          </DropdownLabel>
          <DropdownSeparator />
          <DropdownItem onSelect={() => void logout()}><LogOut /> Sign out</DropdownItem>
        </DropdownContent>
      </Dropdown>
    </header>
  );
}
