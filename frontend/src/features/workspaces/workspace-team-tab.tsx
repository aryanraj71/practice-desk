"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import { UserMinus, UserPlus, Users } from "lucide-react";
import { useAssignment, useWorkspace } from "./hooks";
import { WorkspaceHeader } from "./workspace-header";
import { useMe } from "@/features/auth/session";
import { useMembers } from "@/features/team/hooks";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { Avatar } from "@/components/ui/misc";
import { EmptyState, errorMessage } from "@/components/ui/states";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { ROLE_LABEL, isAdminRole } from "@/lib/utils";

export function WorkspaceTeamTab() {
  const { ws } = useParams<{ ws: string }>();
  const me = useMe();
  const admin = isAdminRole(me.active_firm?.role);
  const { data } = useWorkspace(ws);
  const members = useMembers(admin);
  const { assign, unassign } = useAssignment(ws);
  const toast = useToast();
  const [pick, setPick] = useState("");

  const assignedIds = new Set(data?.members.map((m) => m.user_id) ?? []);
  const candidates = (members.data ?? []).filter((m) => m.role === "accountant" && !assignedIds.has(m.user_id));

  return (
    <>
      <WorkspaceHeader />
      <div className="max-w-5xl space-y-5 px-8 py-6">
        {admin ? (
          <Card>
            <CardHeader title="Assign an accountant" description="Accountants only see client workspaces they're assigned to. Owners and admins see every client." />
            <div className="flex items-center gap-2 px-4 py-3">
              <div className="w-80">
                <NativeSelect value={pick} onChange={(e) => setPick(e.target.value)} aria-label="Accountant to assign" disabled={members.isPending || candidates.length === 0}>
                  <option value="">{members.isPending ? "Loading members…" : candidates.length === 0 ? "No unassigned accountants" : "Select an accountant"}</option>
                  {candidates.map((c) => <option key={c.user_id} value={c.user_id}>{c.full_name} · {c.email}</option>)}
                </NativeSelect>
              </div>
              <Button
                variant="primary"
                disabled={!pick}
                loading={assign.isPending}
                onClick={() => assign.mutate(pick, {
                  onSuccess: () => { toast({ tone: "ok", title: "Accountant assigned" }); setPick(""); },
                  onError: (e) => toast({ tone: "danger", title: "Couldn't assign", description: errorMessage(e) }),
                })}
              >
                <UserPlus /> Assign
              </Button>
            </div>
          </Card>
        ) : null}

        <Card>
          <CardHeader title="People with access" description="Everyone who can open this client's documents and chat." />
          {!data || data.members.length === 0 ? (
            <EmptyState icon={Users} title="No one is assigned yet" description="Owners and admins always have access." />
          ) : (
            <Table>
              <THead><TR><TH>Name</TH><TH>Role</TH><TH className="w-32"><span className="sr-only">Actions</span></TH></TR></THead>
              <TBody>
                {data.members.map((m) => (
                  <TR key={m.user_id}>
                    <TD>
                      <div className="flex items-center gap-2.5"><Avatar name={m.full_name} /><span className="font-medium">{m.full_name}</span>{m.user_id === me.user.id ? <span className="text-xs text-muted-foreground">(you)</span> : null}</div>
                    </TD>
                    <TD><Badge tone={m.role === "accountant" ? "info" : m.role === "client" ? "warn" : "accent"}>{ROLE_LABEL[m.role] ?? m.role}</Badge></TD>
                    <TD className="text-right">
                      {admin && m.role === "accountant" ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={unassign.isPending && unassign.variables === m.user_id}
                          onClick={() => unassign.mutate(m.user_id, {
                            onSuccess: () => toast({ tone: "ok", title: `${m.full_name} unassigned` }),
                            onError: (e) => toast({ tone: "danger", title: "Couldn't unassign", description: errorMessage(e) }),
                          })}
                        >
                          <UserMinus /> Unassign
                        </Button>
                      ) : null}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </Card>
      </div>
    </>
  );
}
