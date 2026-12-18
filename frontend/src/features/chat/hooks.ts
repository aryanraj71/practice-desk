"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { ChatMessage } from "@/lib/types";

export function useSessions(wsId: string) {
  return useQuery({ queryKey: qk.sessions(wsId), queryFn: () => api.sessions(wsId) });
}

export function useMessages(wsId: string, sid: string | null) {
  return useQuery({
    queryKey: qk.messages(wsId, sid ?? "none"),
    queryFn: () => api.messages(wsId, sid as string),
    enabled: !!sid,
  });
}

export function useCreateSession(wsId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (title?: string) => api.createSession(wsId, title),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.sessions(wsId) }),
  });
}

export function useAsk(wsId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { question: string; document_id?: string; sessionId: string }) =>
      api.ask(wsId, b.sessionId, { question: b.question, document_id: b.document_id }),
    onSuccess: (res, vars) => {
      qc.setQueryData<ChatMessage[]>(qk.messages(wsId, vars.sessionId), (prev) => [
        ...(prev ?? []), res.user_message, res.assistant_message,
      ]);
      void qc.invalidateQueries({ queryKey: qk.sessions(wsId) });
    },
  });
}
