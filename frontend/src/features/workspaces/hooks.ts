"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import { useMe } from "@/features/auth/session";

export function useFirmId(): string {
  const me = useMe();
  return me.active_firm?.id ?? "none";
}

export function useWorkspaces() {
  const firmId = useFirmId();
  return useQuery({
    queryKey: qk.workspaces(firmId),
    queryFn: api.workspaces,
    // Keep sidebar processing indicators fresh while anything is moving.
    refetchInterval: (q) => {
      const list = q.state.data;
      return list?.some((w) => (w.document_counts?.queued ?? 0) + (w.document_counts?.processing ?? 0) > 0) ? 4000 : 30_000;
    },
  });
}

export function useWorkspace(wsId: string) {
  return useQuery({ queryKey: qk.workspace(wsId), queryFn: () => api.workspace(wsId) });
}

export function useCreateWorkspace() {
  const qc = useQueryClient();
  const firmId = useFirmId();
  return useMutation({
    mutationFn: (name: string) => api.createWorkspace(name),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.workspaces(firmId) }),
  });
}

export function useAssignment(wsId: string) {
  const qc = useQueryClient();
  const firmId = useFirmId();
  const invalidate = () => Promise.all([
    qc.invalidateQueries({ queryKey: qk.workspace(wsId), exact: true }),
    qc.invalidateQueries({ queryKey: qk.members(firmId) }),
  ]);
  const assign = useMutation({ mutationFn: (userId: string) => api.assign(wsId, userId), onSuccess: invalidate });
  const unassign = useMutation({ mutationFn: (userId: string) => api.unassign(wsId, userId), onSuccess: invalidate });
  return { assign, unassign };
}
