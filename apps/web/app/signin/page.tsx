"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

function SignIn() {
  const router = useRouter();
  const next = useSearchParams().get("next");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  return (
    <AuthCard title="Sign in" footer={<>No account? <Link className="font-semibold text-brand" href="/signup">Start a free trial</Link></>}>
      <form method="post" className="grid gap-4" onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        setBusy(true);
        setErr(null);
        try {
          const me = await api("/auth/login", { method: "POST", body: { email: f.get("email"), password: f.get("password") } });
          const dest = next && next.startsWith("/") && !next.startsWith("//") ? next : me.active_organization ? "/dashboard" : "/onboarding";
          router.replace(dest);
        } catch (e) {
          setErr(e);
          setBusy(false);
        }
      }}>
        <Field label="Email"><Input id="email" name="email" type="email" autoComplete="email" required /></Field>
        <Field label="Password"><Input id="password" name="password" type="password" autoComplete="current-password" required /></Field>
        <ErrorBox error={err} />
        <Button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
        <Link href="/forgot-password" className="text-center text-sm text-zinc-500 hover:underline">Forgot password?</Link>
      </form>
    </AuthCard>
  );
}

export default function Page() {
  return <Suspense><SignIn /></Suspense>;
}
