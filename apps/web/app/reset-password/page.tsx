"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input, Notice } from "@/components/ui";
import { api } from "@/lib/api";

function Reset() {
  const token = useSearchParams().get("token") || "";
  const [ok, setOk] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  return (
    <AuthCard title="Choose a new password">
      {ok ? <Notice>Password changed. <Link className="font-semibold underline" href="/signin">Sign in</Link></Notice> : (
        <form method="post" className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          if (f.get("p1") !== f.get("p2")) return setErr(new Error("Passwords do not match"));
          try {
            await api("/auth/reset-password", { method: "POST", body: { token, password: f.get("p1") } });
            setOk(true);
          } catch (e) { setErr(e); }
        }}>
          <Field label="New password" hint="At least 10 characters."><Input id="p1" name="p1" type="password" minLength={10} required autoComplete="new-password" /></Field>
          <Field label="Repeat"><Input id="p2" name="p2" type="password" minLength={10} required autoComplete="new-password" /></Field>
          <ErrorBox error={err} />
          <Button type="submit" disabled={!token}>Save password</Button>
        </form>
      )}
    </AuthCard>
  );
}

export default function Page() {
  return <Suspense><Reset /></Suspense>;
}
