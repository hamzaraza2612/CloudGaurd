"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { AuthCard } from "@/components/AuthCard";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { useSetup } from "@/lib/setup";

function SignIn() {
  const router = useRouter();
  const sp = useSearchParams();
  const next = sp.get("next");
  const ssoError = sp.get("sso_error");
  const [err, setErr] = useState<unknown>(ssoError ? new Error(ssoError) : null);
  const [busy, setBusy] = useState(false);
  const [ticket, setTicket] = useState<string | null>(null);
  const [useRecovery, setUseRecovery] = useState(false);
  const [ssoEmail, setSsoEmail] = useState(false);
  const setup = useSetup().data;
  const company = setup?.edition === "company";
  const done = (me: any) => {
    const dest = next && next.startsWith("/") && !next.startsWith("//") ? next : me.active_organization ? "/dashboard" : "/onboarding";
    router.replace(dest);
  };
  const footer = setup?.needs_setup ? <>First time here? <Link className="font-semibold text-brand" href="/signup">Set up CloudGuard</Link></>
    : company ? <>No account? Ask your administrator for an invitation.</>
    : <>No account? <Link className="font-semibold text-brand" href="/signup">Start a free trial</Link></>;

  if (ticket) {
    return (
      <AuthCard title="Two-factor authentication" footer={<button className="font-semibold text-brand" onClick={() => { setTicket(null); setErr(null); }}>Back to sign in</button>}>
        <form className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          const code = String(new FormData(e.currentTarget).get("code") || "");
          setBusy(true); setErr(null);
          try { done(await api("/auth/login/mfa", { method: "POST", body: { mfa_ticket: ticket, code } })); } catch (x) { setErr(x); setBusy(false); }
        }}>
          <div className="flex items-start gap-3 rounded-lg bg-zinc-50 p-3 text-sm text-zinc-600 dark:bg-zinc-800/60 dark:text-zinc-300">
            {useRecovery ? <KeyRound size={18} className="mt-0.5 shrink-0" aria-hidden /> : <ShieldCheck size={18} className="mt-0.5 shrink-0 text-brand" aria-hidden />}
            {useRecovery ? "Enter one of the recovery codes you saved when you turned on two-factor authentication. Each code works once." : "Open your authenticator app and enter the 6-digit code for CloudGuard."}
          </div>
          <Field label={useRecovery ? "Recovery code" : "Authentication code"}>
            <Input id="code" name="code" required autoFocus autoComplete="one-time-code" inputMode={useRecovery ? "text" : "numeric"}
              pattern={useRecovery ? undefined : "[0-9 ]{6,7}"} maxLength={useRecovery ? 20 : 7} placeholder={useRecovery ? "xxxxx-xxxxx" : "123 456"} className="text-center font-mono text-lg tracking-widest" />
          </Field>
          <ErrorBox error={err} />
          <Button type="submit" disabled={busy}>{busy ? "Checking…" : "Verify"}</Button>
          <button type="button" className="text-center text-sm text-zinc-500 hover:underline" onClick={() => { setUseRecovery(!useRecovery); setErr(null); }}>
            {useRecovery ? "Use the authenticator app instead" : "Lost your phone? Use a recovery code"}
          </button>
        </form>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Sign in" footer={footer}>
      {setup?.sso === "button" && (
        <>
          <a href="/api/v1/auth/sso/start" className="flex min-h-10 items-center justify-center gap-2 rounded-lg border border-zinc-300 bg-white text-sm font-semibold hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:hover:bg-zinc-800">
            <KeyRound size={16} aria-hidden />Sign in with single sign-on
          </a>
          <div className="my-4 flex items-center gap-3 text-xs text-zinc-500"><span className="h-px flex-1 bg-zinc-200 dark:bg-zinc-800" />or with a password<span className="h-px flex-1 bg-zinc-200 dark:bg-zinc-800" /></div>
        </>
      )}
      {ssoEmail ? (
        <form className="grid gap-4" onSubmit={(e) => {
          e.preventDefault();
          window.location.href = `/api/v1/auth/sso/start?email=${encodeURIComponent(String(new FormData(e.currentTarget).get("email") || ""))}`;
        }}>
          <Field label="Work email" hint="We send you to your company's sign-in page."><Input id="sso-email" name="email" type="email" required autoComplete="email" /></Field>
          <Button type="submit">Continue</Button>
          <button type="button" className="text-center text-sm text-zinc-500 hover:underline" onClick={() => setSsoEmail(false)}>Sign in with a password</button>
        </form>
      ) : (
        <form method="post" className="grid gap-4" onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          setBusy(true);
          setErr(null);
          try {
            const r = await api("/auth/login", { method: "POST", body: { email: f.get("email"), password: f.get("password") } });
            if (r.mfa_required) { setTicket(r.mfa_ticket); setBusy(false); return; }
            done(r);
          } catch (x) {
            setErr(x);
            setBusy(false);
          }
        }}>
          <Field label="Email"><Input id="email" name="email" type="email" autoComplete="email" required /></Field>
          <Field label="Password"><Input id="password" name="password" type="password" autoComplete="current-password" required /></Field>
          <ErrorBox error={err} />
          <Button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
          <div className="flex justify-between text-sm text-zinc-500">
            <Link href="/forgot-password" className="hover:underline">Forgot password?</Link>
            {setup?.sso === "email" && <button type="button" className="hover:underline" onClick={() => setSsoEmail(true)}>Use single sign-on</button>}
          </div>
        </form>
      )}
    </AuthCard>
  );
}

export default function Page() {
  return <Suspense><SignIn /></Suspense>;
}
