"use client";

import { useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Toggle({ on, label, hint, onChange, disabled }: { on: boolean; label: string; hint: string; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="flex items-start justify-between gap-4 py-2">
      <span><span className="block text-sm font-medium">{label}</span><span className="block text-xs text-zinc-500">{hint}</span></span>
      <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange(!on)}
        className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full transition disabled:opacity-50 ${on ? "bg-brand" : "bg-zinc-300 dark:bg-zinc-700"}`}>
        <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${on ? "left-[22px]" : "left-0.5"}`} />
      </button>
    </label>
  );
}

/** Required two-factor authentication and OpenID Connect single sign-on. */
function Security() {
  const sec = useApi<any>("/organizations/current/security");
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState<string | null>(null);
  if (sec.loading) return <Card title="Security"><Spinner /></Card>;
  if (sec.error) return <Card title="Security"><ErrorBox error={sec.error} retry={sec.reload} /></Card>;
  const s = sec.data;
  const put = async (body: object, m: string) => {
    setErr(null); setOk(null);
    try { await api("/organizations/current/security", { method: "PUT", body }); await sec.reload(); setOk(m); return true; } catch (x) { setErr(x); return false; }
  };
  return (
    <Card className="mt-4" title="Security & sign-in">
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="divide-y divide-zinc-100 dark:divide-zinc-800">
          <Toggle on={s.require_2fa} label="Require two-factor authentication" hint="Everyone must use an authenticator app. People without it are sent to set it up. SSO sign-ins rely on your identity provider's own second step."
            onChange={(v) => put({ require_2fa: v }, v ? "Two-factor authentication is now required." : "Two-factor authentication is optional.")} />
          <Toggle on={s.sso_enabled} label="Single sign-on (OpenID Connect)" hint="Show a “Sign in with single sign-on” button. Save the provider settings first."
            onChange={(v) => put({ sso_enabled: v }, v ? "Single sign-on is on." : "Single sign-on is off.")} disabled={!s.sso} />
          <Toggle on={s.sso_enforced} label="Only allow single sign-on" hint="Password sign-in stays open for owners only, so you can still get in if the provider is down."
            onChange={(v) => put({ sso_enforced: v }, v ? "Password sign-in is now limited to owners." : "Password sign-in is allowed again.")} disabled={!s.sso_enabled} />
        </div>
        <form className="grid gap-3" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          await put({ sso: { issuer: f.get("issuer"), client_id: f.get("client_id"), client_secret: f.get("client_secret") || "", allowed_domains: f.get("domains") || "",
            default_role: f.get("role"), auto_provision: f.get("auto") === "on" } }, "Identity provider saved. Turn on single sign-on to use it.");
        }}>
          <div className="text-sm font-medium">Identity provider</div>
          <p className="text-xs text-zinc-500">Works with Google Workspace, Microsoft Entra ID (Azure AD), Okta, Keycloak, Authentik and other OpenID Connect providers. Register CloudGuard as a web app with this redirect URL:</p>
          <code className="break-all rounded-md bg-zinc-50 px-2 py-1.5 text-xs dark:bg-zinc-950">{s.callback_url}</code>
          <Field label="Issuer URL" hint="Google: https://accounts.google.com · Microsoft: https://login.microsoftonline.com/<tenant-id>/v2.0">
            <Input name="issuer" required defaultValue={s.sso?.issuer || ""} placeholder="https://accounts.google.com" />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Client ID"><Input name="client_id" required defaultValue={s.sso?.client_id || ""} /></Field>
            <Field label="Client secret" hint={s.sso?.has_secret ? "Saved. Leave blank to keep it." : undefined}><Input name="client_secret" type="password" autoComplete="off" required={!s.sso?.has_secret} /></Field>
          </div>
          <Field label="Allowed email domains" hint="Comma separated, e.g. yourcompany.com. Empty allows any account the provider signs in.">
            <Input name="domains" defaultValue={s.sso?.allowed_domains || ""} placeholder="yourcompany.com" />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Role for new people"><Select name="role" defaultValue={s.sso?.default_role || "viewer"}><option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Admin</option></Select></Field>
            <label className="flex items-center gap-2 pt-6 text-sm"><input type="checkbox" name="auto" defaultChecked={!!s.sso?.auto_provision} className="h-4 w-4" />Create accounts on first sign-in</label>
          </div>
          <div className="flex items-center gap-2"><Button type="submit">Save provider</Button>{s.sso && <Pill tone={s.sso_enabled ? "green" : "zinc"}>{s.sso_enabled ? "In use" : "Saved, not in use"}</Pill>}</div>
        </form>
      </div>
    </Card>
  );
}

export default function Settings() {
  const { can, tz, reload: reloadMe } = useSession();
  const org = useApi<any>("/organizations/current");
  const audit = useApi<any>(can("admin") ? "/audit-logs?limit=50" : null);
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState<string | null>(null);
  if (org.loading) return <Spinner />;
  if (org.error) return <ErrorBox error={org.error} retry={org.reload} />;
  const o = org.data;
  const save = async (body: object, m: string) => { setErr(null); setOk(null); try { await api("/organizations/current", { method: "PATCH", body }); await org.reload(); await reloadMe(); setOk(m); } catch (e) { setErr(e); } };
  return (
    <>
      <PageHeader title="Organization settings" />
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="General">
          <form method="post" className="grid gap-3" onSubmit={(e) => { e.preventDefault(); save({ name: new FormData(e.currentTarget).get("name") }, "Saved."); }}>
            <Field label="Organization name"><Input id="org-name" name="name" defaultValue={o.name} disabled={!can("admin")} minLength={2} maxLength={120} required /></Field>
            {can("admin") && <div><Button type="submit">Save</Button></div>}
          </form>
          <p className="mt-3 text-xs text-zinc-500">Organization ID: <code>{o.id}</code></p>
        </Card>
        <Card title="Container logs">
          <p className="text-sm">Collection is <b>{o.log_collection_enabled ? "enabled" : "disabled"}</b> for all servers in this organization. Each server can also be switched off on its page.</p>
          <p className="mt-2 text-sm text-zinc-500">Retention is fixed at 7 UTC calendar days. Application logs can contain secrets or personal data; keep them out of your logs where you can.</p>
          {can("admin") && <Button className="mt-3" variant="secondary" onClick={() => save({ log_collection_enabled: !o.log_collection_enabled }, "Log collection updated.")}>{o.log_collection_enabled ? "Disable log collection" : "Enable log collection"}</Button>}
        </Card>
      </div>
      {can("admin") && <Security />}
      {can("admin") && (
        <Card className="mt-4" title="Audit log">
          {audit.loading ? <Spinner /> : audit.error ? <ErrorBox error={audit.error} /> : (
            <Table head={["When", "Action", "Actor", "Resource", "IP"]}>
              {audit.data.items.map((a: any) => <tr key={a.id}><td className="whitespace-nowrap text-zinc-500">{dt(a.created_at, tz)}</td><td className="font-mono text-xs">{a.action}</td><td>{a.actor || a.actor_type}</td><td className="text-xs">{a.resource_type ? `${a.resource_type} ${a.resource_id?.slice(0, 8) ?? ""}` : "—"}</td><td className="text-xs">{a.ip || "—"}</td></tr>)}
            </Table>
          )}
        </Card>
      )}
    </>
  );
}
