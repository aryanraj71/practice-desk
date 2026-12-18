"use client";

import type { ReactNode } from "react";
import { Lock } from "lucide-react";
import { useMe } from "@/features/auth/session";
import { EmptyState } from "@/components/ui/states";
import { isAdminRole } from "@/lib/utils";

export function AdminOnly({ children }: { children: ReactNode }) {
  const me = useMe();
  if (!isAdminRole(me.active_firm?.role)) {
    return <EmptyState className="py-24" icon={Lock} title="Only owners and admins can view this page" description="Ask a firm owner if you need access." />;
  }
  return <>{children}</>;
}
