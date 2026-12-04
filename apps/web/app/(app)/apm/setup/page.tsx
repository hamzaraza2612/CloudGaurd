"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Card, Confirm, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Ctx = { base: string; grpc: string; key: string };
const ENV = ({ base, key }: Ctx, sep = "\n", pre = "") => [
  `${pre}OTEL_SERVICE_NAME=my-api`, `${pre}OTEL_RESOURCE_ATTRIBUTES=service.version=1.0.0,deployment.environment=production`,
  `${pre}OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`, `${pre}OTEL_EXPORTER_OTLP_ENDPOINT=${base}`, `${pre}OTEL_EXPORTER_OTLP_HEADERS="authorization=Bearer ${key}"`,
  `${pre}OTEL_TRACES_EXPORTER=otlp`, `${pre}OTEL_METRICS_EXPORTER=otlp`, `${pre}OTEL_LOGS_EXPORTER=otlp`].join(sep);

const SNIPPETS: Record<string, { note: string; code: (c: Ctx) => string }> = {
  "Any app (environment variables)": { note: "Every OpenTelemetry SDK reads these. Traces, metrics and logs go to /v1/traces, /v1/metrics and /v1/logs under the endpoint.", code: (c) => ENV(c) },
  Python: { note: "Django, Flask, FastAPI, Celery, requests, SQLAlchemy, psycopg, redis and more are instrumented automatically.", code: (c) => `pip install opentelemetry-distro opentelemetry-exporter-otlp-proto-http
opentelemetry-bootstrap -a install

${ENV(c, "\n", "export ")}
export OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true
opentelemetry-instrument gunicorn app:app` },
  "Node.js": { note: "Express, Fastify, NestJS, Next.js server, http, pg, mysql, mongodb, redis and more.", code: (c) => `npm install @opentelemetry/api @opentelemetry/auto-instrumentations-node

${ENV(c, "\n", "export ")}
node --require @opentelemetry/auto-instrumentations-node/register server.js` },
  Java: { note: "Spring Boot, Servlet, JDBC, Hibernate, Kafka, gRPC and more, with no code change.", code: (c) => `curl -LO https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar

${ENV(c, "\n", "export ")}
java -javaagent:opentelemetry-javaagent.jar -jar app.jar` },
  ".NET": { note: "ASP.NET Core, HttpClient, SqlClient, Entity Framework Core. Works on Linux, Windows and IIS (set the variables on the app pool).", code: (c) => `# Automatic (no code change): the .NET auto-instrumentation
curl -sSfL https://github.com/open-telemetry/opentelemetry-dotnet-instrumentation/releases/latest/download/otel-dotnet-auto-install.sh -O
sh ./otel-dotnet-auto-install.sh && . $HOME/.otel-dotnet-auto/instrument.sh
${ENV(c, "\n", "export ")}
dotnet MyApi.dll

# Windows / IIS (PowerShell as Administrator)
# Install-Module OpenTelemetry.DotNet.Auto -Scope AllUsers
# Install-OpenTelemetryCore; Register-OpenTelemetryForIIS
# then set the OTEL_* variables above on the app pool or machine` },
  Go: { note: "Go has no automatic agent: add the SDK once in main(), then wrap net/http, gRPC and database/sql with the otel contrib packages.", code: (c) => `go get go.opentelemetry.io/otel go.opentelemetry.io/otel/sdk \\
  go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp \\
  go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp

// main.go — the exporter reads OTEL_EXPORTER_OTLP_ENDPOINT and _HEADERS
exp, _ := otlptracehttp.New(ctx)
tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp))
otel.SetTracerProvider(tp)
defer tp.Shutdown(ctx)
http.Handle("/", otelhttp.NewHandler(mux, "server"))

${ENV(c, "\n", "export ")}` },
  PHP: { note: "Laravel, Symfony, Slim, PDO, curl and Guzzle, through the PHP extension and auto packages.", code: (c) => `pecl install opentelemetry     # then add extension=opentelemetry to php.ini
composer require open-telemetry/sdk open-telemetry/exporter-otlp \\
  open-telemetry/opentelemetry-auto-laravel open-telemetry/opentelemetry-auto-pdo

OTEL_PHP_AUTOLOAD_ENABLED=true
${ENV(c)}` },
  Ruby: { note: "Rails, Sinatra, Rack, ActiveRecord, Net::HTTP, Redis, Sidekiq.", code: (c) => `bundle add opentelemetry-sdk opentelemetry-exporter-otlp opentelemetry-instrumentation-all

# config/initializers/opentelemetry.rb
require "opentelemetry/sdk"
require "opentelemetry/exporter/otlp"
require "opentelemetry/instrumentation/all"
OpenTelemetry::SDK.configure { |c| c.use_all }

${ENV(c, "\n", "export ")}` },
  "OTLP over gRPC": { note: "For SDKs or collectors that prefer gRPC (port 4317). Open the port in your firewall; the key goes in the authorization metadata.", code: (c) => `OTEL_EXPORTER_OTLP_PROTOCOL=grpc
OTEL_EXPORTER_OTLP_ENDPOINT=${c.grpc}
OTEL_EXPORTER_OTLP_HEADERS="authorization=Bearer ${c.key}"` },
  "OpenTelemetry Collector": { note: "Already run a collector? Add CloudGuard as an exporter for traces, metrics and logs.", code: (c) => `exporters:
  otlphttp/cloudguard:
    endpoint: ${c.base}
    headers:
      authorization: "Bearer ${c.key}"
service:
  pipelines:
    traces:  { receivers: [otlp], exporters: [otlphttp/cloudguard] }
    metrics: { receivers: [otlp], exporters: [otlphttp/cloudguard] }
    logs:    { receivers: [otlp], exporters: [otlphttp/cloudguard] }` },
  "Docker Compose": { note: "Set the same variables on the container.", code: (c) => `services:
  api:
    environment:
${ENV(c).split("\n").map((l) => `      ${l.replace("=", ": ").replace(/"/g, "")}`).join("\n")}` },
  "Mobile (iOS / Android)": { note: "Use the OpenTelemetry Swift or Android SDK with an OTLP/HTTP exporter pointed at the endpoint; spans show up as a service like any other. Do not ship a server ingest key you cannot rotate: put a small proxy in front if the app is public.", code: (c) => `endpoint: ${c.base}/v1/traces
header:   authorization: Bearer ${c.key}` },
};

export default function ApmSetup() {
  const { can, tz } = useSession();
  const admin = can("admin");
  const keys = useApi<any>(admin ? "/ingest-keys" : null);
  const [newKey, setNewKey] = useState("");
  const [lang, setLang] = useState(Object.keys(SNIPPETS)[0]);
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [del, setDel] = useState<any>(null);
  const base = keys.data?.base_url || (typeof window !== "undefined" ? window.location.origin : "");
  const ctx: Ctx = { base, grpc: keys.data?.grpc_endpoint || base.replace(/:\d+$/, "") + ":4317", key: newKey || "cgk_YOUR_KEY" };
  const code = SNIPPETS[lang].code(ctx);
  const deploy = `curl -X POST ${base}/v1/deployments \\
  -H "authorization: Bearer ${ctx.key}" -H "content-type: application/json" \\
  -d '{"service":"my-api","version":"'$GIT_TAG'","revision":"'$GIT_SHA'","description":"Deployed from CI"}'`;
  return (
    <>
      <PageHeader crumbs={[{ href: "/apm", label: "APM" }, { label: "Connect an app" }]} title="Connect an app"
        subtitle="CloudGuard speaks standard OpenTelemetry: traces, metrics and logs over OTLP/HTTP (protobuf or JSON) or gRPC. Any language with an OpenTelemetry SDK works." />
      <ErrorBox error={err} />
      {!admin ? <Notice tone="amber">Ask an admin to create an ingest key for you.</Notice> : (
        <Card title="1. Create an ingest key" className="mb-4">
          {newKey && <Notice>Copy this key now, it is shown only once: <code className="break-all font-mono">{newKey}</code></Notice>}
          <form className="flex flex-wrap items-end gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null);
            try { const r = await api("/ingest-keys", { method: "POST", body: { name: f.get("name"), kind: "server" } }); setNewKey(r.key); (e.target as HTMLFormElement).reset(); keys.reload(); } catch (x) { setErr(x); }
          }}>
            <Field label="Key name"><Input name="name" required maxLength={120} placeholder="production" /></Field>
            <Button type="submit">Create key</Button>
          </form>
          {keys.loading ? <Spinner /> : keys.data?.items.length > 0 && (
            <div className="mt-4"><Table head={["Name", "Type", "Key", "Created", "Last used", ""]}>
              {keys.data.items.map((k: any) => (
                <tr key={k.id} className={k.revoked ? "opacity-50" : ""}>
                  <td className="font-medium">{k.name}</td><td>{k.kind === "browser" ? "Browser" : "Server"}</td><td className="font-mono text-xs">{k.prefix}…</td><td>{dt(k.created_at, tz)}</td>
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
        <p className="mt-3 text-sm text-zinc-500">{SNIPPETS[lang].note}</p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-ink p-4 text-xs leading-5 text-zinc-100">{code}</pre>
        <Button variant="secondary" className="mt-2" onClick={async () => { try { await navigator.clipboard.writeText(code); setCopied(true); } catch { setCopied(false); } }}>{copied ? "Copied" : "Copy"}</Button>
        <p className="mt-3 text-sm text-zinc-500">Traces show up under APM within a few seconds. Exceptions recorded on spans are grouped in the Errors inbox. Span data, including SQL text, is kept for 7 days.
          Avoid putting passwords or personal data into span attributes.</p>
      </Card>
      <Card className="mt-4" title="3. Mark deployments (optional)">
        <p className="text-sm text-zinc-500">A new <code>service.version</code> is recorded as a deployment automatically. To add the commit and a note, call this from your CI/CD after each deploy; it shows as a marker on every APM chart.</p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-ink p-4 text-xs leading-5 text-zinc-100">{deploy}</pre>
      </Card>
      <Card className="mt-4" title="Browser and mobile">
        <p className="text-sm text-zinc-500">For page speed and JavaScript errors from real visitors, use <Link className="text-brand hover:underline" href="/browser">Browser monitoring</Link>: a separate public browser key and a one-line script. Mobile apps: pick “Mobile” above.</p>
      </Card>
      <Confirm open={!!del} title="Revoke ingest key?" body={`Apps using "${del?.name}" stop sending traces immediately.`} confirmLabel="Revoke" onClose={() => setDel(null)} onConfirm={async () => { await api(`/ingest-keys/${del.id}`, { method: "DELETE" }); keys.reload(); }} />
    </>
  );
}
