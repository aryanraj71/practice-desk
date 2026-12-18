"use client";

import { useEffect, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Building2 } from "lucide-react";
import { useSession } from "@/features/auth/session";
import { EmptyState } from "@/components/ui/states";
import { Button } from "@/components/ui/button";
import { FullPageSpinner } from "./full-page";
import { Sidebar } from "./sidebar";
import { Topbar } from "./topbar";

export function AppShell({ children }: { children: ReactNode }) {
  const { state, logout } = useSession();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (state.status === "anonymous") router.replace(`/login?next=${encodeURIComponent(pathname || "/clients")}`);
  }, [state.status, router, pathname]);

  if (state.status !== "authenticated") return <FullPageSpinner />;

  if (!state.me.active_firm) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <EmptyState
          icon={Building2}
          title="You're not a member of any practice yet"
          description="Ask a firm owner or admin to send you an invitation, or create your own practice."
          action={<Button onClick={() => void logout()}>Sign out</Button>}
        />
      </div>
    );
  }

  return (
    <div className="flex h-screen min-w-[1024px] overflow-hidden bg-background">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar />
        <main className="min-h-0 flex-1 overflow-y-auto scroll-thin">{children}</main>
      </div>
    </div>
  );
}
