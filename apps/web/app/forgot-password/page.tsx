"use client";

import Link from "next/link";
import { useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input, Notice } from "@/components/ui";
import { api } from "@/lib/api";

export default function Forgot() {
  const [done, setDone] = useState<null | { email_configured: boolean }>(null);
  const [err, setErr] = useState<unknown>(null);
  return (
    <AuthCard title="Reset your password" footer={<Link className="text-brand" href="/signin">Back to sign in</Link>}>
      {done ? (
        done.email_configured
          ? <Notice>If an account exists for that address, a reset link is on its way. The link expires in 30 minutes.</Notice>
          : <Notice tone="amber">Email delivery is not configured on this installation. Ask your administrator to reset your password with the CloudGuard CLI.</Notice>
      ) : (
        <form method="post" className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          try {
            setDone(await api("/auth/forgot-password", { method: "POST", body: { email: new FormData(e.currentTarget).get("email") } }));
          } catch (e) { setErr(e); }
        }}>
          <Field label="Email"><Input id="email" name="email" type="email" required /></Field>
          <ErrorBox error={err} />
          <Button type="submit">Send reset link</Button>
        </form>
      )}
    </AuthCard>
  );
}
