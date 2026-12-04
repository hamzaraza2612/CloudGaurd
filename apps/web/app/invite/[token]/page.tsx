"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function Invite() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const { data, error, loading } = useApi<{ email: string; role: string; organization_name: string; has_account: boolean }>(`/invitations/${encodeURIComponent(token)}`);
  const [err, setErr] = useState<unknown>(null);
  if (loading) return <AuthCard title="Invitation"><Spinner /></AuthCard>;
  if (error || !data) return <AuthCard title="Invitation"><ErrorBox error={error || "Invitation not found"} /></AuthCard>;
  return (
    <AuthCard title={`Join ${data.organization_name}`}>
      <p className="mb-4 text-sm text-zinc-600 dark:text-zinc-400">You were invited as <b>{data.role}</b> ({data.email}).</p>
      {data.has_account ? (
        <form method="post" className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api("/auth/login", { method: "POST", body: { email: data.email, password: new FormData(e.currentTarget).get("password") } });
            await api(`/invitations/${encodeURIComponent(token)}/accept`, { method: "POST" });
            router.replace("/dashboard");
          } catch (e) { setErr(e); }
        }}>
          <Field label="Your password"><Input id="password" name="password" type="password" required autoComplete="current-password" /></Field>
          <ErrorBox error={err} />
          <Button type="submit">Sign in and join</Button>
          <Link href="/forgot-password" className="text-center text-sm text-zinc-500">Forgot password?</Link>
        </form>
      ) : (
        <form method="post" className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          try {
            await api("/auth/register", { method: "POST", body: { email: data.email, name: f.get("name"), password: f.get("password"), invitation_token: token } });
            router.replace("/dashboard");
          } catch (e) { setErr(e); }
        }}>
          <Field label="Your name"><Input id="name" name="name" maxLength={120} /></Field>
          <Field label="Choose a password" hint="At least 10 characters."><Input id="password" name="password" type="password" minLength={10} required autoComplete="new-password" /></Field>
          <ErrorBox error={err} />
          <Button type="submit">Create account and join</Button>
        </form>
      )}
    </AuthCard>
  );
}
