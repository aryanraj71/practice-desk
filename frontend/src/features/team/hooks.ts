"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { Role } from "@/lib/types";
import { useFirmId } from "@/features/workspaces/hooks";

export function useMembers(enabled = true) {
  const firmId = useFirmId();
  return useQuery({ queryKey: qk.members(firmId), queryFn: api.members, enabled });
}

export function useInvitations(enabled = true) {
  const firmId = useFirmId();
  return useQuery({ queryKey: qk.invitations(firmId), queryFn: api.invitations, enabled });
}

export function useCreateInvitation() {
  const qc = useQueryClient();
  const firmId = useFirmId();
  return useMutation({
    mutationFn: (b: { email: string; role: Role; workspace_id?: string }) => api.createInvitation(b),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.invitations(firmId) }),
  });
}

export function useMemberMutations() {
  const qc = useQueryClient();
  const firmId = useFirmId();
  const done = () => qc.invalidateQueries({ queryKey: qk.members(firmId) });
  const updateRole = useMutation({ mutationFn: (b: { userId: string; role: Role }) => api.updateMember(b.userId, b.role), onSuccess: done });
  const remove = useMutation({ mutationFn: (userId: string) => api.removeMember(userId), onSuccess: done });
  return { updateRole, remove };
}
