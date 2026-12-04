"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Status } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";

type Tok = { id: string; token: string; expires_at: string; install_command: string };

export default function AddServer() {
  const { can, tz } = useSession();
  const [tok, setTok] = useState<Tok | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [status, setStatus] = useState<{ used: boolean; expired: boolean; server_id: string | null } | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!tok) return;
    const t = setInterval(async () => {
      try {
        const s = await api(`/servers/enrollment-tokens/${tok.id}`);
        setStatus(s);
        if (s.used || s.expired) clearInterval(t);
      } catch { /* keep polling */ }
    }, 4000);
    return () => clearInterval(t);
  }, [tok]);

  if (!can("admin")) return <ErrorBox error="Only admins and owners can add servers." />;
  return (
    <>
      <PageHeader title="Add a server" crumbs={[{ href: "/servers", label: "Servers" }, { label: "Add" }]} />
      <div className="grid max-w-3xl gap-4">
        <Card title="1. Name the server">
          <form className="flex flex-wrap items-end gap-3" onSubmit={async (e) => {
            e.preventDefault();
            setErr(null);
            try {
              setTok(await api("/servers/enrollment-tokens", { method: "POST", body: { server_name: new FormData(e.currentTarget).get("name") || null } }));
              setStatus(null);
            } catch (e) { setErr(e); }
          }}>
            <div className="min-w-60 flex-1"><Field label="Display name" hint="Optional. Defaults to the host name."><Input id="name" name="name" maxLength={120} placeholder="prod-web-01" /></Field></div>
            <Button type="submit">{tok ? "Generate a new token" : "Generate install command"}</Button>
          </form>
          <ErrorBox error={err} />
        </Card>
        {tok && (
          <Card title="2. Run this on the server as root">
            <p className="mb-2 text-sm text-zinc-600 dark:text-zinc-400">Requires a Linux host with systemd, curl and Python 3.8+. The token works once and expires {dt(tok.expires_at, tz)}. It is shown only now.</p>
            <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-ink p-3 font-mono text-sm text-emerald-200">{tok.install_command}</pre>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button variant="secondary" onClick={async () => { try { await navigator.clipboard.writeText(tok.install_command); setCopied(true); } catch { setCopied(false); } }}>{copied ? "Copied" : "Copy command"}</Button>
              <Link href="/help" className="inline-flex min-h-10 items-center text-sm text-brand hover:underline">Manual installation, firewalls and Docker notes</Link>
            </div>
          </Card>
        )}
        {tok && (
          <Card title="3. Wait for the agent">
            {status?.used && status.server_id ? (
              <Notice>Server enrolled. <Link className="font-semibold underline" href={`/servers/${status.server_id}`}>Open server</Link></Notice>
            ) : status?.expired ? (
              <ErrorBox error="This token expired before it was used. Generate a new one." />
            ) : (
              <Status value="pending" label="Waiting for the agent to enroll…" />
            )}
          </Card>
        )}
      </div>
    </>
  );
}
