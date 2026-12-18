"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import { useFirmId } from "@/features/workspaces/hooks";

export function useOps() {
  const firmId = useFirmId();
  return useQuery({ queryKey: qk.ops(firmId), queryFn: api.ops, refetchInterval: 5000 });
}

export function useFirm() {
  const firmId = useFirmId();
  return useQuery({ queryKey: qk.firm(firmId), queryFn: api.firm });
}
