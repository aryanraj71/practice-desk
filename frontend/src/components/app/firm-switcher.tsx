"use client";

import { useState } from "react";
import { Check, ChevronsUpDown, Plus } from "lucide-react";
import Link from "next/link";
import { useMe, useSession } from "@/features/auth/session";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { useToast } from "@/components/ui/toast";
import { errorMessage } from "@/components/ui/states";
import { ROLE_LABEL, cn, initials } from "@/lib/utils";

function FirmMark({ name, className }: { name: string; className?: string }) {
  return (
    <span className={cn("flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-foreground text-2xs font-semibold text-background", className)} aria-hidden>
      {initials(name)}
    </span>
  );
}

export function FirmSwitcher() {
  const me = useMe();
  const { switchFirm } = useSession();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const active = me.active_firm!;

  return (
    <Dropdown>
      <DropdownTrigger
        className="flex w-full items-center gap-2.5 rounded-lg border bg-background px-2 py-1.5 text-left shadow-xs hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        disabled={busy}
        aria-label={`Active firm: ${active.name}. Switch firm`}
      >
        <FirmMark name={active.name} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold leading-5">{active.name}</span>
          <span className="block text-2xs text-muted-foreground">{ROLE_LABEL[active.role] ?? active.role}</span>
        </span>
        <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      </DropdownTrigger>
      <DropdownContent className="w-[232px]">
        <DropdownLabel>Firms</DropdownLabel>
        {me.memberships.map((m) => (
          <DropdownItem
            key={m.firm_id}
            onSelect={async () => {
              if (m.firm_id === active.id) return;
              setBusy(true);
              try { await switchFirm(m.firm_id); toast({ tone: "ok", title: `Switched to ${m.firm_name}` }); }
              catch (e) { toast({ tone: "danger", title: "Couldn't switch firm", description: errorMessage(e) }); }
              finally { setBusy(false); }
            }}
          >
            <FirmMark name={m.firm_name} className="h-5 w-5 rounded text-[9px]" />
            <span className="min-w-0 flex-1">
              <span className="block truncate">{m.firm_name}</span>
              <span className="block text-2xs text-muted-foreground">{ROLE_LABEL[m.role] ?? m.role}</span>
            </span>
            {m.firm_id === active.id ? <Check className="text-accent" aria-label="Active" /> : null}
          </DropdownItem>
        ))}
        <DropdownSeparator />
        <DropdownItem asChild>
          <Link href="/signup" className="text-muted-foreground"><Plus /> Create another practice</Link>
        </DropdownItem>
      </DropdownContent>
    </Dropdown>
  );
}
