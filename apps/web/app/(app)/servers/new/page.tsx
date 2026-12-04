"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Status } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";

type Tok = { id: string; token: string; expires_at: string; install_command: string; windows_install_command?: string; kubernetes_install_command?: string; api_url?: string };
type Platform = "linux" | "windows" | "kubernetes";

const PLATFORMS: { key: Platform; label: string; run: string; needs: string }[] = [
  { key: "linux", label: "Linux", run: "Run this on the server as root", needs: "Requires a Linux host with systemd, curl and Python 3.8+." },
  { key: "windows", label: "Windows", run: "Run this in PowerShell as Administrator", needs: "Windows Server 2016+ or Windows 10+, PowerShell 5.1 or 7. Installs a SYSTEM scheduled task that reports every 30 seconds, including event log errors, services, IIS and SQL Server." },
  { key: "kubernetes", label: "Kubernetes", run: "Run this where kubectl points at the cluster", needs: "Creates a read-only service account and one pod in the cloudguard namespace that reports every node and pod (CPU and memory need metrics-server)." },
];

export default function AddServer() {
  const { can, tz } = useSession();
  const [tok, setTok] = useState<Tok | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [status, setStatus] = useState<{ used: boolean; expired: boolean; server_id: string | null } | null>(null);
  const [copied, setCopied] = useState(false);
  const [platform, setPlatform] = useState<Platform>("linux");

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

  const cmd = !tok ? "" : platform === "windows" ? tok.windows_install_command || "" : platform === "kubernetes" ? tok.kubernetes_install_command || "" : tok.install_command;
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
          <Card title={`2. ${PLATFORMS.find((p) => p.key === platform)!.run}`}>
            <div role="tablist" aria-label="Platform" className="mb-3 flex gap-1">
              {PLATFORMS.map((p) => <Button key={p.key} role="tab" aria-selected={platform === p.key} variant={platform === p.key ? "primary" : "ghost"} className="min-h-9" onClick={() => { setPlatform(p.key); setCopied(false); }}>{p.label}</Button>)}
            </div>
            <p className="mb-2 text-sm text-zinc-600 dark:text-zinc-400">{PLATFORMS.find((p) => p.key === platform)!.needs} The token works once and expires {dt(tok.expires_at, tz)}. It is shown only now.</p>
            <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-lg bg-ink p-3 font-mono text-sm text-emerald-200">{cmd}</pre>
            {platform === "windows" && tok.api_url?.startsWith("https://") && <p className="mt-2 text-xs text-zinc-500">With a self-signed certificate, Windows refuses the connection until it trusts it: copy the CloudGuard certificate (cert.pem) to the host and run <code>Import-Certificate -FilePath cert.pem -CertStoreLocation Cert:\LocalMachine\Root</code> first.</p>}
            {platform === "kubernetes" && <p className="mt-2 text-xs text-zinc-500">The whole cluster appears as one server; nodes are listed under Services and pods under Containers. Remove it with <code>kubectl delete namespace cloudguard</code>.</p>}
            <div className="mt-2 flex flex-wrap gap-2">
              <Button variant="secondary" onClick={async () => { try { await navigator.clipboard.writeText(cmd); setCopied(true); } catch { setCopied(false); } }}>{copied ? "Copied" : "Copy command"}</Button>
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
