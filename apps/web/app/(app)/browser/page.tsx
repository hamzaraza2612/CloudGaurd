"use client";

import Link from "next/link";
import { useState } from "react";
import { useTimeRange } from "@/components/prefs";
import { useSession } from "@/components/session";
import { Button, Card, Empty, ErrorBox, Field, Input, Notice, PageHeader, Spinner, Table } from "@/components/ui";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Setup() {
  const keys = useApi<any>("/ingest-keys");
  const [f, setF] = useState({ name: "Website", origins: "" });
  const [made, setMade] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const base = keys.data?.base_url || (typeof window !== "undefined" ? window.location.origin : "");
  const browserKeys = (keys.data?.items || []).filter((k: any) => k.kind === "browser" && !k.revoked);
  const snippet = (key: string) => `<script src="${base}/api/v1/rum.js" data-key="${key}" data-app="shop" defer></script>`;
  return (
    <Card title="Add browser monitoring to a website">
      <ol className="grid list-decimal gap-3 pl-5 text-sm">
        <li>Create a browser key. It is public (it ends up in your page source) and can only send page data, nothing else. Limit it to your site&apos;s domains.
          <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={async (e) => {
            e.preventDefault(); setErr(null);
            try {
              const r = await api<any>("/ingest-keys", { method: "POST", body: { name: f.name, kind: "browser", allowed_origins: f.origins.split(/[\s,]+/).filter(Boolean) } });
              setMade(r); keys.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input required maxLength={100} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
            <Field label="Allowed sites" hint="e.g. https://shop.example.com *.example.com (empty = any site)"><Input value={f.origins} onChange={(e) => setF({ ...f, origins: e.target.value })} placeholder="https://shop.example.com" /></Field>
            <Button type="submit">Create browser key</Button>
          </form>
          <ErrorBox error={err} />
        </li>
        <li>Paste this into the <code>&lt;head&gt;</code> of every page. Change <code>data-app</code> to the name you want to see here.
          <pre className="mt-2 overflow-x-auto rounded-lg bg-zinc-100 p-3 font-mono text-xs dark:bg-zinc-950">{snippet(made?.key || browserKeys[0]?.prefix ? (made?.key || `${browserKeys[0].prefix}…`) : "cgb_YOUR_KEY")}</pre>
          {made && <Notice>Key created. Copy the snippet now: the full key is shown only once.</Notice>}
        </li>
        <li>Open your site. Page views, Core Web Vitals and JavaScript errors appear here within a minute. No cookies are set and query strings are never sent.</li>
      </ol>
      {base.startsWith("https://") && /^\d+\.\d+\.\d+\.\d+|:\d+/.test(base.replace("https://", "")) && (
        <p className="mt-3 text-xs text-amber-600">Browsers only send data to a CloudGuard address with a trusted HTTPS certificate. With a self-signed certificate, put CloudGuard behind a real domain first.</p>
      )}
    </Card>
  );
}

export default function Browser() {
  const { can } = useSession();
  const { minutes } = useTimeRange();
  const a = useApi<any>(`/rum/apps?minutes=${Math.max(minutes, 15)}`, 60000);
  return (
    <>
      <PageHeader title="Browser monitoring" subtitle="What real visitors experience: page load speed, Core Web Vitals and JavaScript errors." />
      {a.loading ? <Spinner /> : a.error ? <ErrorBox error={a.error} retry={a.reload} /> : a.data.items.length === 0 ? (
        <Empty title="No page views in this range">{can("admin") ? "Follow the steps below to add the script to your website." : "Ask an admin to add the browser script to your website."}</Empty>
      ) : (
        <Card title="Websites">
          <Table head={["App", "Page views", "Sessions", "JS errors", "Last view"]}>
            {a.data.items.map((x: any) => (
              <tr key={x.app}><td><Link className="font-medium text-brand hover:underline" href={`/browser/${encodeURIComponent(x.app)}`}>{x.app}</Link></td>
                <td className="tabular-nums">{x.page_views}</td><td className="tabular-nums">{x.sessions}</td><td className={x.errors ? "text-red-600" : ""}>{x.errors}</td><td className="text-zinc-500">{ago(x.last_seen)}</td></tr>
            ))}
          </Table>
        </Card>
      )}
      {can("admin") && <div className="mt-4"><Setup /></div>}
    </>
  );
}
