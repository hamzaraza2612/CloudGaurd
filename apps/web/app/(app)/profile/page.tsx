"use client";

import { useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Select } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";

const ZONES = typeof Intl !== "undefined" && "supportedValuesOf" in Intl ? (Intl as any).supportedValuesOf("timeZone") as string[] : ["UTC"];

export default function Profile() {
  const { me, reload } = useSession();
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState<string | null>(null);
  if (!me) return null;
  return (
    <>
      <PageHeader title="Your profile" subtitle={me.user.email} />
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Profile">
          <form method="post" className="grid gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null); setOk(null);
            try { await api("/me", { method: "PATCH", body: { name: f.get("name"), timezone: f.get("tz") } }); await reload(); setOk("Profile saved."); } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input id="p-name" name="name" defaultValue={me.user.name} maxLength={120} /></Field>
            <Field label="Display timezone" hint="Data is stored in UTC and shown in this timezone."><Select id="p-tz" name="tz" defaultValue={me.user.timezone}>{["UTC", ...ZONES.filter((z) => z !== "UTC")].map((z) => <option key={z}>{z}</option>)}</Select></Field>
            <div><Button type="submit">Save</Button></div>
          </form>
        </Card>
        <Card title="Change password">
          <form method="post" className="grid gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null); setOk(null);
            try { await api("/me/password", { method: "POST", body: { current_password: f.get("cur"), new_password: f.get("new") } }); (e.target as HTMLFormElement).reset(); setOk("Password changed. Other sessions were signed out."); } catch (x) { setErr(x); }
          }}>
            <Field label="Current password"><Input id="p-cur" name="cur" type="password" required autoComplete="current-password" /></Field>
            <Field label="New password" hint="At least 10 characters."><Input id="p-new" name="new" type="password" minLength={10} required autoComplete="new-password" /></Field>
            <div><Button type="submit">Change password</Button></div>
          </form>
        </Card>
      </div>
    </>
  );
}
