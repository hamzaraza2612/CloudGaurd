"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function SignUp() {
  const router = useRouter();
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  return (
    <AuthCard title="Create your account" footer={<>Already have an account? <Link className="font-semibold text-brand" href="/signin">Sign in</Link></>}>
      <form method="post" className="grid gap-4" onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        if (f.get("password") !== f.get("password2")) return setErr(new Error("Passwords do not match"));
        setBusy(true);
        setErr(null);
        try {
          await api("/auth/register", { method: "POST", body: { name: f.get("name"), email: f.get("email"), password: f.get("password"), organization_name: f.get("org") } });
          router.replace("/dashboard");
        } catch (e) {
          setErr(e);
          setBusy(false);
        }
      }}>
        <Field label="Your name"><Input id="name" name="name" autoComplete="name" maxLength={120} /></Field>
        <Field label="Work email"><Input id="email" name="email" type="email" autoComplete="email" required /></Field>
        <Field label="Company or team name"><Input id="org" name="org" required minLength={2} maxLength={120} /></Field>
        <Field label="Password" hint="At least 10 characters."><Input id="password" name="password" type="password" autoComplete="new-password" minLength={10} required /></Field>
        <Field label="Repeat password"><Input id="password2" name="password2" type="password" autoComplete="new-password" minLength={10} required /></Field>
        <ErrorBox error={err} />
        <Button type="submit" disabled={busy}>{busy ? "Creating…" : "Create account"}</Button>
      </form>
    </AuthCard>
  );
}
