"use client";

import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";

const ZONES = typeof Intl !== "undefined" && "supportedValuesOf" in Intl ? (Intl as any).supportedValuesOf("timeZone") as string[] : ["UTC"];

function Codes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  return (
    <div className="grid gap-3">
      <Notice tone="amber">Save these recovery codes somewhere safe (a password manager). Each one signs you in once if you lose your phone. They are not shown again.</Notice>
      <ul className="grid grid-cols-2 gap-1 rounded-lg bg-zinc-50 p-3 font-mono text-sm dark:bg-zinc-950">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      <div className="flex gap-2">
        <Button type="button" variant="secondary" onClick={() => navigator.clipboard?.writeText(codes.join("\n"))}>Copy</Button>
        <Button type="button" variant="secondary" onClick={() => {
          const a = document.createElement("a");
          a.href = URL.createObjectURL(new Blob([`CloudGuard recovery codes\n\n${codes.join("\n")}\n`], { type: "text/plain" }));
          a.download = "cloudguard-recovery-codes.txt"; a.click();
        }}>Download</Button>
        <Button type="button" onClick={onDone}>I saved them</Button>
      </div>
    </div>
  );
}

function TwoFactor() {
  const { me, reload } = useSession();
  const [setup, setSetup] = useState<{ secret: string; otpauth_url: string } | null>(null);
  const [qr, setQr] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [mode, setMode] = useState<"" | "disable" | "codes">("");
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    if (setup) QRCode.toDataURL(setup.otpauth_url, { margin: 1, width: 200 }).then(setQr).catch(() => setQr(""));
  }, [setup]);
  if (!me) return null;
  const on = !!me.user.mfa_enabled;
  const sso = me.auth_method === "sso";
  return (
    <Card title={<span className="flex items-center gap-2">Two-factor authentication {on ? <Pill tone="green">On</Pill> : <Pill tone="amber">Off</Pill>}</span>}>
      <ErrorBox error={err} />
      {codes ? <Codes codes={codes} onDone={() => { setCodes(null); reload(); }} /> : on ? (
        <div className="grid gap-3">
          <p className="flex items-start gap-2 text-sm text-zinc-600 dark:text-zinc-400"><ShieldCheck size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden />
            Sign-in asks for a code from your authenticator app. {me.user.recovery_codes_left ?? 0} recovery codes left.</p>
          {mode ? (
            <form className="grid gap-3" onSubmit={async (e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              setErr(null);
              try {
                if (mode === "disable") { await api("/me/mfa/disable", { method: "POST", body: { password: f.get("pw"), code: f.get("code") } }); setMode(""); await reload(); }
                else { const r = await api("/me/mfa/recovery-codes", { method: "POST", body: { password: f.get("pw") } }); setMode(""); setCodes(r.recovery_codes); }
              } catch (x) { setErr(x); }
            }}>
              <Field label="Password"><Input name="pw" type="password" required autoComplete="current-password" /></Field>
              {mode === "disable" && <Field label="Current code or a recovery code"><Input name="code" required autoComplete="one-time-code" /></Field>}
              <div className="flex gap-2"><Button type="submit" variant={mode === "disable" ? "danger" : "primary"}>{mode === "disable" ? "Turn off" : "Create new codes"}</Button><Button type="button" variant="ghost" onClick={() => setMode("")}>Cancel</Button></div>
            </form>
          ) : (
            <div className="flex flex-wrap gap-2"><Button variant="secondary" onClick={() => setMode("codes")}>New recovery codes</Button><Button variant="ghost" onClick={() => setMode("disable")}>Turn off</Button></div>
          )}
        </div>
      ) : setup ? (
        <form className="grid gap-3" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          setErr(null);
          try { const r = await api("/me/mfa/enable", { method: "POST", body: { password: f.get("pw") || "", code: f.get("code") } }); setSetup(null); setCodes(r.recovery_codes); } catch (x) { setErr(x); }
        }}>
          <ol className="list-decimal space-y-1 pl-5 text-sm text-zinc-600 dark:text-zinc-400">
            <li>Install an authenticator app: Google Authenticator, Microsoft Authenticator, 1Password or Authy.</li>
            <li>Scan this QR code with it (or type the key).</li>
            <li>Enter the 6-digit code it shows.</li>
          </ol>
          <div className="flex flex-wrap items-center gap-4">
            {/* eslint-disable-next-line @next/next/no-img-element -- local data: URL, nothing to optimise */}
            {qr ? <img src={qr} alt="QR code for your authenticator app" width={168} height={168} className="rounded-lg bg-white p-1.5" /> : <div className="h-[168px] w-[168px] rounded-lg bg-zinc-100 dark:bg-zinc-800" />}
            <div className="min-w-0 text-xs text-zinc-500">Key<div className="mt-1 break-all font-mono text-sm text-ink dark:text-zinc-100">{setup.secret.match(/.{1,4}/g)?.join(" ")}</div></div>
          </div>
          <Field label="6-digit code"><Input name="code" required inputMode="numeric" autoComplete="one-time-code" maxLength={7} className="font-mono tracking-widest" /></Field>
          {!sso && <Field label="Your password"><Input name="pw" type="password" required autoComplete="current-password" /></Field>}
          <div className="flex gap-2"><Button type="submit">Turn on</Button><Button type="button" variant="ghost" onClick={() => setSetup(null)}>Cancel</Button></div>
        </form>
      ) : (
        <div className="grid gap-3">
          <p className="flex items-start gap-2 text-sm text-zinc-600 dark:text-zinc-400"><ShieldAlert size={18} className="mt-0.5 shrink-0 text-amber-500" aria-hidden />
            Protect your account with a second step at sign-in: a 6-digit code from an app on your phone. A stolen password alone is then not enough.</p>
          <div><Button onClick={async () => { setErr(null); try { setSetup(await api("/me/mfa/setup", { method: "POST" })); } catch (x) { setErr(x); } }}>Set up two-factor authentication</Button></div>
        </div>
      )}
    </Card>
  );
}

export default function Profile() {
  const { me, reload } = useSession();
  const [err, setErr] = useState<unknown>(null);
  const [ok, setOk] = useState<string | null>(null);
  if (!me) return null;
  return (
    <>
      <PageHeader title="Profile & security" subtitle={me.user.email} />
      {me.mfa_setup_required && <Notice tone="amber">Your organization requires two-factor authentication. Turn it on below to continue using CloudGuard.</Notice>}
      <ErrorBox error={err} />{ok && <Notice>{ok}</Notice>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <TwoFactor />
        <Card title="Profile">
          <form method="post" className="grid gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null); setOk(null);
            try { await api("/me", { method: "PATCH", body: { name: f.get("name"), timezone: f.get("tz"), phone: String(f.get("phone") || "").replace(/[\s-]/g, "") } }); await reload(); setOk("Profile saved."); } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input id="p-name" name="name" defaultValue={me.user.name} maxLength={120} /></Field>
            <Field label="Mobile number for on-call SMS" hint="International format, e.g. +923001234567. Used only when you are paged.">
              <Input id="p-phone" name="phone" type="tel" defaultValue={me.user.phone || ""} placeholder="+923001234567" maxLength={20} />
            </Field>
            <Field label="Display timezone" hint="Data is stored in UTC and shown in this timezone."><Select id="p-tz" name="tz" defaultValue={me.user.timezone}>{["UTC", ...ZONES.filter((z) => z !== "UTC")].map((z) => <option key={z}>{z}</option>)}</Select></Field>
            <div><Button type="submit">Save</Button></div>
          </form>
        </Card>
        {me.auth_method !== "sso" && (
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
        )}
      </div>
    </>
  );
}
