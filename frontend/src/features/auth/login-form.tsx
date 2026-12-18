"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { FieldRow, Input } from "@/components/ui/input";
import { InlineError } from "@/components/ui/states";
import { useSession } from "./session";
import { homeFor, safeNext } from "./safe-next";

export function LoginForm() {
  const { state, applyMe } = useSession();
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (state.status === "authenticated") router.replace(next ?? homeFor(state.me));
  }, [state, next, router]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      const me = await api.login({ email: email.trim(), password });
      applyMe(me);
      router.replace(next ?? homeFor(me));
    } catch (err) {
      setError(err);
      setPending(false);
    }
  }

  return (
    <div>
      <h1>Sign in to Practice Desk</h1>
      <p className="mt-2 text-base text-muted-foreground">Enter your work email and password to continue.</p>

      <form onSubmit={onSubmit} className="mt-8 space-y-5" noValidate>
        <FieldRow label="Work email" htmlFor="email">
          <Input id="email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@firm.com" />
        </FieldRow>
        <FieldRow label="Password" htmlFor="password">
          <Input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </FieldRow>
        <InlineError error={error} />
        <Button type="submit" variant="primary" size="lg" className="w-full" loading={pending} disabled={!email || !password}>
          Sign in
        </Button>
      </form>

      <p className="mt-6 text-center text-sm text-muted-foreground">
        New to Practice Desk? <Link href="/signup" className="font-semibold text-accent underline-offset-4 hover:underline">Create a practice</Link>
      </p>

    </div>
  );
}
