"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Card, Empty, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select, Spinner, Status, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { STATE_TONE, uptimeLabel } from "@/lib/uptime";


function sslPill(m: any) {
  if (!m.ssl_expires_at) return null;
  const days = Math.floor((new Date(m.ssl_expires_at).getTime() - Date.now()) / 86400000);
  return <Pill tone={days < 0 ? "red" : days <= m.ssl_expiry_days ? "amber" : "green"}>{days < 0 ? "TLS expired" : `TLS ${days}d`}</Pill>;
}

export default function Uptime() {
  const { can, tz } = useSession();
  const mons = useApi<any>("/monitors", 20000);
  const page = useApi<any>("/status-page");
  const [kind, setKind] = useState("http");
  const [show, setShow] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [saved, setSaved] = useState("");
  const admin = can("admin");
  const items: any[] = mons.data?.items || [];
  const down = items.filter((m) => m.state === "down").length;

  return (
    <>
      <PageHeader title="Uptime" subtitle="Checks your websites, APIs and ports from the CloudGuard server, and warns before TLS certificates expire."
        actions={admin && <Button onClick={() => setShow(!show)}>{show ? "Close" : "Add monitor"}</Button>} />
      <ErrorBox error={err} />
      {show && admin && (
        <Card title="New monitor" className="mb-4">
          <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null);
            try {
              await api("/monitors", { method: "POST", body: {
                name: f.get("name"), kind, target: f.get("target"), method: kind === "http" ? f.get("method") : "GET",
                expected_status: kind === "http" ? f.get("expected") : "200-399", keyword: kind === "http" ? f.get("keyword") || null : null,
                interval_seconds: Number(f.get("interval")), timeout_seconds: Number(f.get("timeout")), failure_threshold: Number(f.get("failures")),
                public: f.get("public") === "on",
              } });
              setShow(false);
              mons.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input id="mon-name" name="name" required maxLength={120} placeholder="Website" /></Field>
            <Field label="Type"><Select id="mon-kind" value={kind} onChange={(e) => setKind(e.target.value)}><option value="http">HTTP(S) URL</option><option value="tcp">TCP port</option></Select></Field>
            <Field label={kind === "http" ? "URL" : "Host:port"}><Input id="mon-target" name="target" required placeholder={kind === "http" ? "https://example.com/health" : "db.example.com:5432"} /></Field>
            {kind === "http" && <>
              <Field label="Method"><Select name="method" defaultValue="GET"><option>GET</option><option>HEAD</option><option>POST</option></Select></Field>
              <Field label="Expected status" hint="e.g. 200-399, 200,301 or 2xx"><Input name="expected" defaultValue="200-399" /></Field>
              <Field label="Must contain (optional)" hint="Text the page must include."><Input name="keyword" maxLength={200} /></Field>
            </>}
            <Field label="Check every"><Select name="interval" defaultValue="60"><option value="30">30 seconds</option><option value="60">1 minute</option><option value="300">5 minutes</option><option value="900">15 minutes</option></Select></Field>
            <Field label="Timeout (seconds)"><Input name="timeout" type="number" min={1} max={60} defaultValue={10} /></Field>
            <Field label="Down after failed checks"><Input name="failures" type="number" min={1} max={10} defaultValue={2} /></Field>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="public" defaultChecked className="h-4 w-4" /> Show on the public status page</label>
            <div className="md:col-span-3"><Button type="submit">Create monitor</Button></div>
          </form>
        </Card>
      )}
      {mons.loading ? <Spinner /> : mons.error ? <ErrorBox error={mons.error} retry={mons.reload} /> : items.length === 0 ? (
        <Empty title="No monitors yet" action={admin && <Button onClick={() => setShow(true)}>Add your first monitor</Button>}>
          Add a URL or a host:port. CloudGuard checks it on a schedule, records response time, and alerts your channels when it goes down.
        </Empty>
      ) : (
        <Card title={down ? <span className="text-red-600">{down} of {items.length} down</span> : `All ${items.length} monitors up`}>
          <Table head={["Name", "State", "Target", "Response", "Uptime 24h", "Uptime 30d", "TLS", "Last check"]}>
            {items.map((m) => (
              <tr key={m.id}>
                <td><Link className="font-medium text-brand hover:underline" href={`/uptime/${m.id}`}>{m.name}</Link></td>
                <td><Status value={STATE_TONE[m.state] || m.state} label={m.state} /></td>
                <td className="max-w-[280px] truncate font-mono text-xs" title={m.target}>{m.target}</td>
                <td className="tabular-nums">{m.last_response_ms != null ? `${Math.round(m.last_response_ms)} ms` : "—"}</td>
                <td className="tabular-nums">{uptimeLabel(m.uptime_24h)}</td>
                <td className="tabular-nums">{uptimeLabel(m.uptime_30d)}</td>
                <td>{sslPill(m) || "—"}</td>
                <td className="whitespace-nowrap text-zinc-500" title={dt(m.last_checked_at, tz)}>{ago(m.last_checked_at)}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      <Card title="Public status page" className="mt-4">
        {page.loading ? <Spinner /> : (
          <>
            {page.data?.page?.enabled && <p className="mb-3 text-sm">Live at <a className="text-brand hover:underline" href={`/status/${page.data.page.slug}`} target="_blank" rel="noreferrer">{page.data.page.url}</a>. It shows monitor names, state and daily uptime, never URLs or hosts.</p>}
            {saved && <Notice>{saved}</Notice>}
            {admin ? (
              <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                setErr(null); setSaved("");
                try {
                  await api("/status-page", { method: "PUT", body: { slug: f.get("slug"), title: f.get("title"), description: f.get("description") || null, enabled: f.get("enabled") === "on" } });
                  setSaved("Status page saved.");
                  page.reload();
                } catch (x) { setErr(x); }
              }}>
                <Field label="Address" hint="Lowercase letters, numbers and dashes."><Input name="slug" required pattern="[a-z0-9][a-z0-9-]*[a-z0-9]" minLength={3} maxLength={64} defaultValue={page.data?.page?.slug || ""} placeholder="acme" /></Field>
                <Field label="Title"><Input name="title" required maxLength={120} defaultValue={page.data?.page?.title || "Service status"} /></Field>
                <Field label="Description (optional)"><Input name="description" maxLength={500} defaultValue={page.data?.page?.description || ""} /></Field>
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="enabled" defaultChecked={page.data?.page?.enabled ?? true} className="h-4 w-4" /> Published</label>
                <div className="md:col-span-3"><Button type="submit" variant="secondary">Save status page</Button></div>
              </form>
            ) : !page.data?.page && <p className="text-sm text-zinc-500">No status page yet. An admin can publish one.</p>}
          </>
        )}
      </Card>
    </>
  );
}
