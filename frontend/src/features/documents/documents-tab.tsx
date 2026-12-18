"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FileImage, FileText, MoreHorizontal, RotateCw, Trash2, AlertTriangle, Inbox } from "lucide-react";
import { useDeleteDocument, useDocuments, useRetry } from "./hooks";
import { StatusBadge } from "./status-badge";
import { UploadZone } from "./upload-zone";
import { useWorkspace } from "@/features/workspaces/hooks";
import { WorkspaceHeader } from "@/features/workspaces/workspace-header";
import { useMe } from "@/features/auth/session";
import type { DocumentSummary } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Dropdown, DropdownContent, DropdownItem, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { EmptyState, ErrorState, errorMessage } from "@/components/ui/states";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Tooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";
import { DOC_TYPE_LABEL, formatBytes, humanize, isAdminRole, relativeTime } from "@/lib/utils";

const DEFAULT_LIMITS = { max_pdfs_per_workspace: 50, max_upload_bytes: 25 * 1024 * 1024, max_files_per_batch: 20 };

export function DocumentsTab() {
  const { ws } = useParams<{ ws: string }>();
  const { data: workspace } = useWorkspace(ws);
  const docs = useDocuments(ws);
  const limits = { ...DEFAULT_LIMITS, ...(workspace?.limits ?? {}) } as typeof DEFAULT_LIMITS;
  const pdfCount = docs.data?.filter((d) => d.mime_type === "application/pdf").length ?? workspace?.limits?.pdf_count ?? 0;
  const inflight = docs.data?.filter((d) => d.status === "queued" || d.status === "processing").length ?? 0;

  return (
    <>
      <WorkspaceHeader />
      <div className="space-y-5 px-8 py-6">
        <UploadZone wsId={ws} limits={limits} pdfCount={pdfCount} />
        <Card>
          <div className="flex items-center justify-between border-b px-4 py-2.5">
            <h2 className="text-sm font-semibold">Documents</h2>
            {inflight > 0 ? <span className="text-xs text-muted-foreground">Refreshing every 2s while {inflight} {inflight === 1 ? "document is" : "documents are"} in progress</span> : null}
          </div>
          {docs.isPending ? (
            <TableSkeleton rows={5} cols={6} />
          ) : docs.isError ? (
            <ErrorState error={docs.error} onRetry={() => void docs.refetch()} />
          ) : docs.data.length === 0 ? (
            <EmptyState icon={Inbox} title="No documents yet" description="Upload invoices, agreements, GST certificates or scanned receipts. Each file is extracted, reconciled and indexed for chat." />
          ) : (
            <DocumentsTable wsId={ws} docs={docs.data} />
          )}
        </Card>
      </div>
    </>
  );
}

function DocumentsTable({ wsId, docs }: { wsId: string; docs: DocumentSummary[] }) {
  const retry = useRetry(wsId);
  const del = useDeleteDocument(wsId);
  const toast = useToast();
  const me = useMe();
  const canDelete = isAdminRole(me.active_firm?.role) || me.active_firm?.role === "accountant";
  const [confirm, setConfirm] = useState<DocumentSummary | null>(null);

  const doRetry = (d: DocumentSummary) =>
    retry.mutate(d.id, {
      onSuccess: () => toast({ tone: "ok", title: "Retry queued", description: `${d.filename} will re-run ${d.failed_stage ?? "the failed stage"}.` }),
      onError: (e) => toast({ tone: "danger", title: "Couldn't retry", description: errorMessage(e) }),
    });

  return (
    <>
      <Table>
        <THead>
          <TR>
            <TH className="w-[38%]">Name</TH>
            <TH>Status</TH>
            <TH>Type</TH>
            <TH numeric>Pages</TH>
            <TH numeric>Size</TH>
            <TH numeric>Warnings</TH>
            <TH>Updated</TH>
            <TH className="w-10"><span className="sr-only">Actions</span></TH>
          </TR>
        </THead>
        <TBody>
          {docs.map((d) => (
            <TR key={d.id} className="hover:bg-subtle">
              <TD className="max-w-0">
                <div className="flex items-center gap-2.5">
                  {d.mime_type === "application/pdf" ? <FileText className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden /> : <FileImage className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />}
                  <div className="min-w-0">
                    <Link href={`/w/${wsId}/documents/${d.id}`} className="block truncate font-medium hover:underline focus-visible:underline">{d.filename}</Link>
                    {d.status === "failed" && d.error_message ? (
                      <p className="truncate text-xs text-danger" title={d.error_message}>{d.error_code ? `${humanize(d.error_code)}: ` : ""}{d.error_message}</p>
                    ) : (
                      <p className="font-mono text-2xs text-muted-foreground">{d.content_sha256.slice(0, 12)}</p>
                    )}
                  </div>
                </div>
              </TD>
              <TD>
                <div className="flex items-center gap-2">
                  <StatusBadge doc={d} />
                  {d.status === "failed" ? (
                    <Button size="sm" onClick={() => doRetry(d)} loading={retry.isPending && retry.variables === d.id}>
                      <RotateCw /> Retry
                    </Button>
                  ) : null}
                </div>
              </TD>
              <TD className="text-muted-foreground">{d.doc_type ? DOC_TYPE_LABEL[d.doc_type] ?? humanize(d.doc_type) : "—"}</TD>
              <TD numeric className="text-muted-foreground">{d.page_count ?? "—"}</TD>
              <TD numeric className="text-muted-foreground">{formatBytes(d.size_bytes)}</TD>
              <TD numeric>
                {d.warnings_count > 0 ? (
                  <Tooltip content="Items flagged for review"><span className="inline-flex items-center gap-1 text-warn"><AlertTriangle className="h-3.5 w-3.5" aria-hidden />{d.warnings_count}</span></Tooltip>
                ) : <span className="text-muted-foreground">0</span>}
              </TD>
              <TD className="whitespace-nowrap text-muted-foreground">{relativeTime(d.updated_at)}</TD>
              <TD>
                <Dropdown>
                  <DropdownTrigger asChild>
                    <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${d.filename}`}><MoreHorizontal /></Button>
                  </DropdownTrigger>
                  <DropdownContent align="end">
                    <DropdownItem asChild><Link href={`/w/${wsId}/documents/${d.id}`}><FileText /> Open inspector</Link></DropdownItem>
                    {d.status === "failed" ? <DropdownItem onSelect={() => doRetry(d)}><RotateCw /> Retry {d.failed_stage ?? ""}</DropdownItem> : null}
                    {canDelete ? (
                      <>
                        <DropdownSeparator />
                        <DropdownItem className="text-danger data-[highlighted]:bg-danger-soft" onSelect={() => setConfirm(d)}><Trash2 /> Delete</DropdownItem>
                      </>
                    ) : null}
                  </DropdownContent>
                </Dropdown>
              </TD>
            </TR>
          ))}
        </TBody>
      </Table>

      <Dialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)}>
        {confirm ? (
          <DialogContent
            title="Delete document?"
            description={<>“{confirm.filename}”, its extracted data and search index entries will be permanently removed. This can&apos;t be undone.</>}
            footer={
              <>
                <Button onClick={() => setConfirm(null)}>Cancel</Button>
                <Button
                  variant="danger"
                  loading={del.isPending}
                  onClick={() => del.mutate(confirm.id, {
                    onSuccess: () => { toast({ tone: "ok", title: "Document deleted" }); setConfirm(null); },
                    onError: (e) => toast({ tone: "danger", title: "Couldn't delete", description: errorMessage(e) }),
                  })}
                >
                  Delete permanently
                </Button>
              </>
            }
          />
        ) : null}
      </Dialog>
    </>
  );
}
