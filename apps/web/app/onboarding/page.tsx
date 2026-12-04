"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function Onboarding() {
  const router = useRouter();
  const [err, setErr] = useState<unknown>(null);
  return (
    <AuthCard title="Create your organization">
      <p className="mb-4 text-sm text-zinc-600 dark:text-zinc-400">Servers, members and billing belong to an organization. You will be its owner.</p>
      <form method="post" className="grid gap-4" onSubmit={async (e) => {
        e.preventDefault();
        try {
          await api("/organizations", { method: "POST", body: { name: new FormData(e.currentTarget).get("name") } });
          router.replace("/dashboard");
        } catch (e) { setErr(e); }
      }}>
        <Field label="Organization name"><Input id="name" name="name" required minLength={2} maxLength={120} /></Field>
        <ErrorBox error={err} />
        <Button type="submit">Continue</Button>
      </form>
    </AuthCard>
  );
}
