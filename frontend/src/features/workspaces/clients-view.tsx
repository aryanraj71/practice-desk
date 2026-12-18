"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FolderOpen, Plus } from "lucide-react";
import { useMe } from "@/features/auth/session";
import { useCreateWorkspace, useWorkspaces } from "./hooks";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { FieldRow, Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/misc";
import { EmptyState, ErrorState, InlineError } from "@/components/ui/states";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { formatDate, isAdminRole } from "@/lib/utils";

export function ClientsView() {
  const me = useMe();
  const admin = isAdminRole(me.active_firm?.role);
  const { data, isPending, isError, error, refetch } = useWorkspaces();

  return (
    <div className="mx-auto max-w-6xl px-8 py-7">
      <PageHeader
        title="Clients"
        description={admin ? "Each client has an isolated workspace for its documents, conversations and team." : "Client workspaces you've been assigned to."}
        actions={admin ? <CreateWorkspaceDialog /> : null}
      />
      <Card>
        {isPending ? (
          <TableSkeleton rows={4} cols={6} />
        ) : isError ? (
          <ErrorState error={error} onRetry={() => void refetch()} />
        ) : data.length === 0 ? (
          <EmptyState
            icon={FolderOpen}
            title={admin ? "Create your first client workspace" : "No clients assigned yet"}
            description={admin ? "A workspace holds one client's invoices, agreements and notices. Nothing is shared between workspaces." : "Ask a firm owner or admin to assign you to a client."}
            action={admin ? <CreateWorkspaceDialog /> : null}
          />
        ) : (
          <Table>
            <THead>
              <TR>
                <TH>Client</TH>
                <TH numeric>Documents</TH>
                <TH numeric>Ready</TH>
                <TH>Pipeline</TH>
                <TH numeric>Failed</TH>
                <TH>Created</TH>
              </TR>
            </THead>
            <TBody>
              {data.map((w) => {
                const c = w.document_counts ?? { total: 0, ready: 0, processing: 0, queued: 0, failed: 0 };
                const inflight = c.processing + c.queued;
                return (
                  <TR key={w.id} className="hover:bg-subtle">
                    <TD>
                      <Link href={`/w/${w.id}`} className="font-medium hover:underline focus-visible:underline">{w.name}</Link>
                      <div className="font-mono text-2xs text-muted-foreground">{w.slug}</div>
                    </TD>
                    <TD numeric>{c.total}</TD>
                    <TD numeric>{c.ready}</TD>
                    <TD>
                      {inflight > 0 ? (
                        <Badge tone="info" dot>{c.processing} processing · {c.queued} queued</Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">Idle</span>
                      )}
                    </TD>
                    <TD numeric>{c.failed > 0 ? <span className="font-medium text-danger">{c.failed}</span> : <span className="text-muted-foreground">0</span>}</TD>
                    <TD className="text-muted-foreground tnum">{formatDate(w.created_at)}</TD>
                  </TR>
                );
              })}
            </TBody>
          </Table>
        )}
      </Card>
    </div>
  );
}

function CreateWorkspaceDialog() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const create = useCreateWorkspace();
  const router = useRouter();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const ws = await create.mutateAsync(name.trim()).catch(() => null);
    if (ws) {
      setOpen(false);
      setName("");
      router.push(`/w/${ws.id}`);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) create.reset(); }}>
      <DialogTrigger asChild>
        <Button variant="primary"><Plus /> New client</Button>
      </DialogTrigger>
      <DialogContent title="New client workspace" description="Documents and chats in this workspace are only visible to owners, admins and accountants you assign.">
        <form onSubmit={onSubmit} className="space-y-4">
          <FieldRow label="Client name" htmlFor="ws-name">
            <Input id="ws-name" autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} placeholder="e.g. Juniper Transit Pvt Ltd" />
          </FieldRow>
          <InlineError error={create.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button type="submit" variant="primary" loading={create.isPending} disabled={!name.trim()}>Create workspace</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
