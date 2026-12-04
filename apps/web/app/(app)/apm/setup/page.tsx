"use client";

import { useState } from "react";
import { Button, Card, Confirm, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const SNIPPETS: Record<string, (ep: string, key: string) => string> = {
  "Any app (environment variables)": (ep, key) => `OTEL_SERVICE_NAME=my-api
OTEL_TRACES_EXPORTER=otlp
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${ep}
OTEL_EXPORTER_OTLP_HEADERS=authorization=Bearer ${key}`,
  Python: (ep, key) => `pip install opentelemetry-distro opentelemetry-exporter-otlp-proto-http
opentelemetry-bootstrap -a install

OTEL_SERVICE_NAME=my-api \\
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${ep} \\
OTEL_EXPORTER_OTLP_HEADERS="authorization=Bearer ${key}" \\
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \\
opentelemetry-instrument gunicorn app:app`,
  "Node.js": (ep, key) => `npm install @opentelemetry/auto-instrumentations-node

export OTEL_SERVICE_NAME=my-api
export OTEL_TRACES_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${ep}
export OTEL_EXPORTER_OTLP_HEADERS="authorization=Bearer ${key}"
node --require @opentelemetry/auto-instrumentations-node/register server.js`,
  Java: (ep, key) => `curl -LO https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar

OTEL_SERVICE_NAME=my-api \\
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \\
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${ep} \\
OTEL_EXPORTER_OTLP_HEADERS="authorization=Bearer ${key}" \\
java -javaagent:opentelemetry-javaagent.jar -jar app.jar`,
  "Docker Compose": (ep, key) => `services:
  api:
    environment:
      OTEL_SERVICE_NAME: my-api
      OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf
      OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: ${ep}
      OTEL_EXPORTER_OTLP_HEADERS: authorization=Bearer ${key}`,
};

export default function ApmSetup() {
  const { can, tz } = useSession();
  const admin = can("admin");
  const keys = useApi<any>(admin ? "/ingest-keys" : null);
  const [newKey, setNewKey] = useState("");
  const [lang, setLang] = useState(Object.keys(SNIPPETS)[0]);
  const [err, setErr] = useState<unknown>(null);
  const [del, setDel] = useState<any>(null);
  const ep = keys.data?.endpoint || (typeof window !== "undefined" ? `${window.location.origin}/v1/traces` : "/v1/traces");
  return (
    <>
      <PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: "Connect an app" }]} title="Connect an app"
        subtitle="CloudGuard accepts standard OpenTelemetry traces over OTLP/HTTP (protobuf or JSON). No vendor agent is needed." />
      <ErrorBox error={err} />
      {!admin ? <Notice tone="amber">Ask an admin to create an ingest key for you.</Notice> : (
        <Card title="1. Create an ingest key" className="mb-4">
          {newKey && <Notice>Copy this key now, it is shown only once: <code className="break-all font-mono">{newKey}</code></Notice>}
          <form className="flex flex-wrap items-end gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null);
            try { const r = await api("/ingest-keys", { method: "POST", body: { name: f.get("name") } }); setNewKey(r.key); (e.target as HTMLFormElement).reset(); keys.reload(); } catch (x) { setErr(x); }
          }}>
            <Field label="Key name"><Input name="name" required maxLength={120} placeholder="production" /></Field>
            <Button type="submit">Create key</Button>
          </form>
          {keys.loading ? <Spinner /> : keys.data?.items.length > 0 && (
            <div className="mt-4"><Table head={["Name", "Key", "Created", "Last used", ""]}>
              {keys.data.items.map((k: any) => (
                <tr key={k.id} className={k.revoked ? "opacity-50" : ""}>
                  <td className="font-medium">{k.name}</td><td className="font-mono text-xs">{k.prefix}…</td><td>{dt(k.created_at, tz)}</td>
                  <td>{k.revoked ? "Revoked" : k.last_used_at ? ago(k.last_used_at) : "Never"}</td>
                  <td>{!k.revoked && <Button variant="ghost" onClick={() => setDel(k)}>Revoke</Button>}</td>
                </tr>
              ))}
            </Table></div>
          )}
        </Card>
      )}
      <Card title="2. Point your app at CloudGuard">
        <Field label="Language or runtime"><Select value={lang} onChange={(e) => setLang(e.target.value)} className="max-w-xs">{Object.keys(SNIPPETS).map((k) => <option key={k}>{k}</option>)}</Select></Field>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-ink p-4 text-xs leading-5 text-zinc-100">{SNIPPETS[lang](ep, newKey || "cgk_YOUR_KEY")}</pre>
        <p className="mt-3 text-sm text-zinc-500">Traces show up under APM within a few seconds. Exceptions recorded on spans are grouped in the Errors inbox. Span data, including SQL text, is kept for 7 days.
          Avoid putting passwords or personal data into span attributes.</p>
      </Card>
      <Confirm open={!!del} title="Revoke ingest key?" body={`Apps using "${del?.name}" stop sending traces immediately.`} confirmLabel="Revoke" onClose={() => setDel(null)} onConfirm={async () => { await api(`/ingest-keys/${del.id}`, { method: "DELETE" }); keys.reload(); }} />
    </>
  );
}
