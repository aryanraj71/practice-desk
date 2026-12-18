"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useSession } from "@/features/auth/session";
import { FullPageSpinner } from "@/components/app/full-page";

export default function Home() {
  const { state } = useSession();
  const router = useRouter();
  useEffect(() => {
    if (state.status === "authenticated") {
      const me = state.me;
      const m = me.memberships.find((x) => x.firm_id === me.active_firm?.id);
      router.replace(m?.role === "client" && m.client_workspace_id ? `/w/${m.client_workspace_id}` : "/clients");
    } else if (state.status === "anonymous") router.replace("/login");
  }, [state, router]);
  return <FullPageSpinner />;
}
