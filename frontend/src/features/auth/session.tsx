"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, setCsrfToken, setUnauthorizedHandler } from "@/lib/api";
import type { Me } from "@/lib/types";

type SessionState =
  | { status: "loading"; me: null }
  | { status: "anonymous"; me: null }
  | { status: "authenticated"; me: Me };

interface SessionContextValue {
  state: SessionState;
  /** Apply a Me payload returned by login/signup/accept/switch-firm. */
  applyMe: (me: Me) => void;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
  switchFirm: (firmId: string) => Promise<void>;
}

const SessionContext = createContext<SessionContextValue | null>(null);

const PUBLIC_PREFIXES = ["/login", "/signup", "/invite"];

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<SessionState>({ status: "loading", me: null });
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const pathRef = useRef(pathname);
  pathRef.current = pathname;

  const applyMe = useCallback((me: Me) => {
    setCsrfToken(me.csrf_token);
    setState({ status: "authenticated", me });
  }, []);

  const clear = useCallback(() => {
    setCsrfToken(null);
    qc.clear();
    setState({ status: "anonymous", me: null });
  }, [qc]);

  const refresh = useCallback(async () => {
    try {
      applyMe(await api.me());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) clear();
      else setState((s) => (s.status === "loading" ? { status: "anonymous", me: null } : s));
    }
  }, [applyMe, clear]);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clear();
      const p = pathRef.current || "/";
      if (!PUBLIC_PREFIXES.some((pre) => p.startsWith(pre))) {
        router.replace(`/login?next=${encodeURIComponent(p)}`);
      }
    });
    return () => setUnauthorizedHandler(null);
  }, [clear, router]);

  const logout = useCallback(async () => {
    try { await api.logout(); } catch { /* session may already be gone */ }
    clear();
    router.replace("/login");
  }, [clear, router]);

  const switchFirm = useCallback(async (firmId: string) => {
    const me = await api.switchFirm(firmId);
    // Drop every cached firm/workspace query so nothing from the previous tenant is shown.
    qc.clear();
    applyMe(me);
    router.push("/clients");
  }, [applyMe, qc, router]);

  const value = useMemo(() => ({ state, applyMe, refresh, logout, switchFirm }), [state, applyMe, refresh, logout, switchFirm]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used within SessionProvider");
  return ctx;
}

/** For components rendered inside the authenticated shell. */
export function useMe(): Me {
  const { state } = useSession();
  if (state.status !== "authenticated") throw new Error("useMe used outside authenticated shell");
  return state.me;
}

export function useActiveFirm() {
  const me = useMe();
  return me.active_firm;
}
