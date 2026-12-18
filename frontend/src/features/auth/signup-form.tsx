"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { FieldRow, Input } from "@/components/ui/input";
import { InlineError } from "@/components/ui/states";
import { useSession } from "./session";

export function SignupForm() {
  const { applyMe } = useSession();
  const router = useRouter();
  const [f, setF] = useState({ full_name: "", email: "", password: "", firm_name: "" });
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);
  const pwTooShort = f.password.length > 0 && f.password.length < 10;
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF((s) => ({ ...s, [k]: e.target.value }));

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      const me = await api.signup({ ...f, email: f.email.trim(), full_name: f.full_name.trim(), firm_name: f.firm_name.trim() });
      applyMe(me);
      router.replace("/clients");
    } catch (err) {
      setError(err);
      setPending(false);
    }
  }

  const valid = f.full_name.trim() && f.email.trim() && f.firm_name.trim() && f.password.length >= 10;

  return (
    <div>
      <h1>Create your practice</h1>
      <p className="mt-2 text-base text-muted-foreground">
        Signing up creates a new practice with you as its owner. Working solo? That&apos;s a one-person practice — you can invite colleagues later.
      </p>
      <form onSubmit={onSubmit} className="mt-8 space-y-5" noValidate>
        <FieldRow label="Full name" htmlFor="full_name">
          <Input id="full_name" autoComplete="name" required value={f.full_name} onChange={set("full_name")} />
        </FieldRow>
        <FieldRow label="Work email" htmlFor="email">
          <Input id="email" type="email" autoComplete="email" required value={f.email} onChange={set("email")} />
        </FieldRow>
        <FieldRow label="Password" htmlFor="password" hint="At least 10 characters." error={pwTooShort ? "Use at least 10 characters." : null}>
          <Input id="password" type="password" autoComplete="new-password" required value={f.password} onChange={set("password")} aria-invalid={pwTooShort || undefined} />
        </FieldRow>
        <FieldRow label="Practice name" htmlFor="firm_name" hint="Shown to everyone you invite, e.g. “Menon & Co. Chartered Accountants”.">
          <Input id="firm_name" autoComplete="organization" required value={f.firm_name} onChange={set("firm_name")} />
        </FieldRow>
        <InlineError error={error} />
        <Button type="submit" variant="primary" size="lg" className="w-full" loading={pending} disabled={!valid}>
          Create practice
        </Button>
      </form>
      <p className="mt-6 text-sm text-muted-foreground">
        Joining an existing firm? Ask an owner or admin for an invitation link. Already have an account? <Link href="/login" className="font-medium text-accent hover:underline">Sign in</Link>.
      </p>
    </div>
  );
}
