"use client";

import { useState, type FormEvent } from "react";
import { Check, Copy, Mail, MailPlus, Trash2, Users } from "lucide-react";
import { useCreateInvitation, useInvitations, useMemberMutations, useMembers } from "./hooks";
import { useMe } from "@/features/auth/session";
import { useWorkspaces } from "@/features/workspaces/hooks";
import { AdminOnly } from "@/components/app/admin-only";
import type { CreatedInvitation, FirmMember, Role } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { FieldRow, Input, NativeSelect } from "@/components/ui/input";
import { Avatar, PageHeader } from "@/components/ui/misc";
import { EmptyState, ErrorState, InlineError, errorMessage } from "@/components/ui/states";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { ROLE_LABEL, formatDate } from "@/lib/utils";

const ROLES: Role[] = ["owner", "admin", "accountant", "client"];

export function TeamView() {
  return (
    <AdminOnly>
      <div className="mx-auto max-w-6xl space-y-6 px-8 py-7">
        <PageHeader title="Team" description="Members of this practice and what they can access." actions={<InviteDialog />} />
        <MembersCard />
        <PendingCard />
      </div>
    </AdminOnly>
  );
}

function MembersCard() {
  const me = useMe();
  const { data, isPending, isError, error, refetch } = useMembers();
  const { updateRole, remove } = useMemberMutations();
  const workspaces = useWorkspaces();
  const wsName = (id: string | null) => workspaces.data?.find((w) => w.id === id)?.name;
  const toast = useToast();
  const [confirm, setConfirm] = useState<FirmMember | null>(null);
  const isOwner = me.active_firm?.role === "owner";

  return (
    <Card>
      <CardHeader title="Members" description={data ? `${data.length} ${data.length === 1 ? "person" : "people"}` : undefined} />
      {isPending ? <TableSkeleton rows={4} cols={4} /> : isError ? <ErrorState error={error} onRetry={() => void refetch()} /> : data.length === 0 ? (
        <EmptyState icon={Users} title="No members" />
      ) : (
        <Table>
          <THead><TR><TH>Member</TH><TH>Role</TH><TH>Client access</TH><TH className="w-12"><span className="sr-only">Actions</span></TH></TR></THead>
          <TBody>
            {data.map((m) => {
              const self = m.user_id === me.user.id;
              const canEdit = !self && (isOwner || m.role !== "owner");
              return (
                <TR key={m.user_id}>
                  <TD>
                    <div className="flex items-center gap-2.5">
                      <Avatar name={m.full_name} />
                      <div className="min-w-0">
                        <p className="truncate font-medium">{m.full_name}{self ? <span className="ml-1.5 text-xs font-normal text-muted-foreground">(you)</span> : null}</p>
                        <p className="truncate text-xs text-muted-foreground">{m.email}</p>
                      </div>
                    </div>
                  </TD>
                  <TD className="w-44">
                    {canEdit ? (
                      <NativeSelect
                        aria-label={`Role for ${m.full_name}`}
                        className="h-7 text-xs"
                        value={m.role}
                        disabled={updateRole.isPending}
                        onChange={(e) => updateRole.mutate({ userId: m.user_id, role: e.target.value as Role }, {
                          onSuccess: () => toast({ tone: "ok", title: "Role updated" }),
                          onError: (err) => toast({ tone: "danger", title: "Couldn't change role", description: errorMessage(err) }),
                        })}
                      >
                        {ROLES.filter((r) => isOwner || r !== "owner").map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
                      </NativeSelect>
                    ) : <Badge tone="accent">{ROLE_LABEL[m.role]}</Badge>}
                  </TD>
                  <TD className="text-muted-foreground">
                    {m.role === "owner" || m.role === "admin" ? "All clients" : m.role === "client" && m.client_workspace_id ? <span>Client of {wsName(m.client_workspace_id) ?? "one workspace"}</span> : m.workspaces.length === 0 ? <span className="text-warn">No clients assigned</span> : m.workspaces.map((w) => w.name).join(", ")}
                  </TD>
                  <TD>
                    {canEdit ? <Button variant="ghost" size="icon-sm" aria-label={`Remove ${m.full_name}`} onClick={() => setConfirm(m)}><Trash2 /></Button> : null}
                  </TD>
                </TR>
              );
            })}
          </TBody>
        </Table>
      )}
      <Dialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)}>
        {confirm ? (
          <DialogContent
            title={`Remove ${confirm.full_name}?`}
            description="They will immediately lose access to every client workspace in this practice. Their uploaded documents stay."
            footer={<>
              <Button onClick={() => setConfirm(null)}>Cancel</Button>
              <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate(confirm.user_id, {
                onSuccess: () => { toast({ tone: "ok", title: "Member removed" }); setConfirm(null); },
                onError: (e) => toast({ tone: "danger", title: "Couldn't remove member", description: errorMessage(e) }),
              })}>Remove member</Button>
            </>}
          />
        ) : null}
      </Dialog>
    </Card>
  );
}

function PendingCard() {
  const { data, isPending, isError, error, refetch } = useInvitations();
  return (
    <Card>
      <CardHeader title="Pending invitations" description="Invitation links are shown once when created and can't be retrieved later." />
      {isPending ? <TableSkeleton rows={2} cols={4} /> : isError ? <ErrorState error={error} onRetry={() => void refetch()} /> : data.length === 0 ? (
        <EmptyState icon={Mail} title="No pending invitations" />
      ) : (
        <Table>
          <THead><TR><TH>Email</TH><TH>Role</TH><TH>Client</TH><TH>Expires</TH></TR></THead>
          <TBody>
            {data.map((i) => (
              <TR key={i.id}>
                <TD className="font-medium">{i.email}</TD>
                <TD><Badge>{ROLE_LABEL[i.role] ?? i.role}</Badge></TD>
                <TD className="text-muted-foreground">{i.workspace_name ?? "—"}</TD>
                <TD className="text-muted-foreground tnum">{formatDate(i.expires_at)}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      )}
    </Card>
  );
}

function InviteDialog() {
  const me = useMe();
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("accountant");
  const [wsId, setWsId] = useState("");
  const [created, setCreated] = useState<CreatedInvitation | null>(null);
  const [copied, setCopied] = useState(false);
  const create = useCreateInvitation();
  const workspaces = useWorkspaces();

  const reset = () => { setEmail(""); setRole("accountant"); setWsId(""); setCreated(null); setCopied(false); create.reset(); };
  const fullUrl = created ? (created.invite_url.startsWith("/") ? `${window.location.origin}${created.invite_url}` : created.invite_url) : "";

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const res = await create.mutateAsync({ email: email.trim(), role, workspace_id: role === "client" ? wsId : undefined }).catch(() => null);
    if (res) setCreated(res);
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) reset(); }}>
      <DialogTrigger asChild><Button variant="primary"><MailPlus /> Invite member</Button></DialogTrigger>
      {created ? (
        <DialogContent title="Invitation created" description={`Share this link with ${created.email}. It is shown only once and expires ${formatDate(created.expires_at)}.`}>
          <div className="flex items-center gap-2">
            <Input readOnly value={fullUrl} className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} aria-label="Invitation link" />
            <Button onClick={async () => { await navigator.clipboard.writeText(fullUrl).catch(() => {}); setCopied(true); }}>
              {copied ? <Check /> : <Copy />}{copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p className="mt-3 text-xs text-muted-foreground">No email is sent in this environment. Anyone with the link can accept as {created.email}.</p>
          <div className="mt-4 flex justify-end"><Button onClick={() => setOpen(false)}>Done</Button></div>
        </DialogContent>
      ) : (
        <DialogContent title="Invite to practice" description={`They'll join ${me.active_firm?.name}.`}>
          <form onSubmit={onSubmit} className="space-y-4">
            <FieldRow label="Email" htmlFor="inv-email">
              <Input id="inv-email" type="email" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" />
            </FieldRow>
            <FieldRow label="Role" htmlFor="inv-role" hint={role === "accountant" ? "Sees only clients you assign." : role === "client" ? "External client: can upload, view and chat in one workspace." : role === "admin" ? "Manages members, invitations and all clients." : "Full control, including other owners."}>
              <NativeSelect id="inv-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
                {ROLES.filter((r) => me.active_firm?.role === "owner" || r !== "owner").map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
              </NativeSelect>
            </FieldRow>
            {role === "client" ? (
              <FieldRow label="Client workspace" htmlFor="inv-ws">
                <NativeSelect id="inv-ws" value={wsId} onChange={(e) => setWsId(e.target.value)}>
                  <option value="">Select a client</option>
                  {(workspaces.data ?? []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
                </NativeSelect>
              </FieldRow>
            ) : null}
            <InlineError error={create.error} />
            <div className="flex justify-end gap-2">
              <Button onClick={() => setOpen(false)}>Cancel</Button>
              <Button type="submit" variant="primary" loading={create.isPending} disabled={!email.trim() || (role === "client" && !wsId)}>Create invitation</Button>
            </div>
          </form>
        </DialogContent>
      )}
    </Dialog>
  );
}
