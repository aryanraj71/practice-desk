"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { DocumentSummary } from "@/lib/types";
import { useFirmId } from "@/features/workspaces/hooks";

export const isInFlight = (d: Pick<DocumentSummary, "status">) => d.status === "queued" || d.status === "processing";

export function useDocuments(wsId: string) {
  return useQuery({
    queryKey: qk.documents(wsId),
    queryFn: () => api.documents(wsId),
    refetchInterval: (q) => (q.state.data?.some(isInFlight) ? 2000 : false),
  });
}

export function useDocument(wsId: string, docId: string) {
  return useQuery({
    queryKey: qk.document(wsId, docId),
    queryFn: () => api.document(wsId, docId),
    refetchInterval: (q) => (q.state.data && isInFlight(q.state.data) ? 2000 : false),
  });
}

export function usePages(wsId: string, docId: string, enabled: boolean) {
  return useQuery({ queryKey: qk.pages(wsId, docId), queryFn: () => api.pages(wsId, docId), enabled });
}

export function useExtraction(wsId: string, docId: string, enabled: boolean) {
  return useQuery({ queryKey: qk.extraction(wsId, docId), queryFn: () => api.extraction(wsId, docId), enabled });
}

export function useUpload(wsId: string) {
  const qc = useQueryClient();
  const firmId = useFirmId();
  return useMutation({
    mutationFn: (files: File[]) => api.upload(wsId, files),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: qk.documents(wsId) });
      void qc.invalidateQueries({ queryKey: qk.workspaces(firmId) });
    },
  });
}

export function useRetry(wsId: string) {
  const qc = useQueryClient();
  const firmId = useFirmId();
  return useMutation({
    mutationFn: (docId: string) => api.retry(wsId, docId),
    onSuccess: (_d, docId) => {
      void qc.invalidateQueries({ queryKey: qk.documents(wsId) });
      void qc.invalidateQueries({ queryKey: qk.document(wsId, docId) });
      void qc.invalidateQueries({ queryKey: qk.workspaces(firmId) });
    },
  });
}

export function useDeleteDocument(wsId: string) {
  const qc = useQueryClient();
  const firmId = useFirmId();
  return useMutation({
    mutationFn: (docId: string) => api.deleteDocument(wsId, docId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.documents(wsId) });
      void qc.invalidateQueries({ queryKey: qk.workspaces(firmId) });
    },
  });
}
