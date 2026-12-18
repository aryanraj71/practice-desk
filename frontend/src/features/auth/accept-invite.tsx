"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { MailX } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import { ROLE_LABEL } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { FieldRow, Input } from "@/components/ui/input";
import { EmptyState, InlineError } from "@/components/ui/states";
import { Skeleton } from "@/components/ui/skeleton";
import { Badge } from "@/components/ui/badge";
import { useSession } from "./session";
import { homeFor } from "./safe-next";

export function AcceptInvite() {
  const { token } = useParams<{ token: string }>();
  const { state, applyMe } = useSession();
  const router = useRouter();
  const inv = useQuery({ queryKey: qk.invitation(token), queryFn: () => api.invitation(token), retry: false });
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);

  if (inv.isPending) {
    return <div className="space-y-3"><Skeleton className="h-6 w-2/3" /><Skeleton className="w-full" /><Skeleton className="h-24 w-full" /></div>;
  }
  if (inv.isError) {
    const expired = inv.error instanceof ApiError && (inv.error.status === 404 || inv.error.status === 410);
    return (
      <EmptyState
        icon={MailX}
        title={expired ? "This invitation is no longer valid" : "Couldn't open this invitation"}
        description={expired ? "It may have expired or already been used. Ask the person who invited you for a new link." : "Please try again in a moment."}
        action={<Link href="/login" className="text-sm font-medium text-accent hover:underline">Go to sign in</Link>}
      />
    );
  }
  const data = inv.data;
  const signedInAs = state.status === "authenticated" ? state.me.user.email : null;
  const sameUser = signedInAs && signedInAs.toLowerCase() === data.email.toLowerCase();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      const me = await api.acceptInvitation(token, { full_name: fullName.trim() || (state.status === "authenticated" ? state.me.user.full_name : ""), password });
      applyMe(me);
      router.replace(homeFor(me));
    } catch (err) {
      setError(err);
      setPending(false);
    }
  }

  return (
    <div>
      <p className="text-xs text-muted-foreground">You&apos;ve been invited to join</p>
      <h1 className="mt-1">{data.firm_name}</h1>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        <Badge tone="accent">{ROLE_LABEL[data.role] ?? data.role}</Badge>
        {data.workspace_name ? <span className="text-muted-foreground">for client <span className="font-medium text-foreground">{data.workspace_name}</span></span> : null}
      </div>
      <p className="mt-3 text-sm text-muted-foreground">Invitation for <span className="font-mono text-foreground">{data.email}</span></p>

      {signedInAs && !sameUser ? (
        <div className="mt-4 rounded-md border bg-warn-soft px-3 py-2 text-sm text-warn">
          You&apos;re signed in as {signedInAs}. Sign out and accept as {data.email}, or ask for an invitation to your current email.
        </div>
      ) : null}

      <form onSubmit={onSubmit} className="mt-8 space-y-5" noValidate>
        {!sameUser ? (
          <FieldRow label="Full name" htmlFor="full_name">
            <Input id="full_name" autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
          </FieldRow>
        ) : null}
        <FieldRow label={sameUser ? "Confirm your password" : "Choose a password"} htmlFor="password" hint={sameUser ? undefined : "At least 10 characters. If you already have an account with this email, sign in first."}>
          <Input id="password" type="password" autoComplete={sameUser ? "current-password" : "new-password"} value={password} onChange={(e) => setPassword(e.target.value)} required />
        </FieldRow>
        <InlineError error={error} />
        <Button type="submit" variant="primary" size="lg" className="w-full" loading={pending} disabled={!password || (!sameUser && !fullName.trim())}>
          Accept invitation
        </Button>
      </form>
    </div>
  );
}
