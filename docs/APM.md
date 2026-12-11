# APM, traces and errors (OpenTelemetry)

CloudGuard receives standard **OpenTelemetry** data, so every language with an OTel SDK works without a vendor agent:
Python, Node.js, Java/Kotlin, .NET (Core and Framework, IIS), Go, PHP, Ruby, Rust, Elixir, C++, Swift/Android (mobile).
Traces, metrics and logs are accepted over **OTLP/HTTP** (`/v1/traces`, `/v1/metrics`, `/v1/logs`, protobuf or JSON)
and **OTLP/gRPC** on port 4317.

1. **APM → Connect an app → Create ingest key** (admins). The key (`cgk_…`) is shown once; it is stored as a SHA-256 hash.
2. Configure the app (any OTel SDK reads these):
   ```bash
   OTEL_SERVICE_NAME=checkout-api
   OTEL_RESOURCE_ATTRIBUTES=service.version=1.4.2,deployment.environment=production
   OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   OTEL_EXPORTER_OTLP_ENDPOINT=https://<your-domain>
   OTEL_EXPORTER_OTLP_HEADERS=authorization=Bearer cgk_...
   OTEL_TRACES_EXPORTER=otlp
   OTEL_METRICS_EXPORTER=otlp
   OTEL_LOGS_EXPORTER=otlp
   ```
   For gRPC: `OTEL_EXPORTER_OTLP_PROTOCOL=grpc` and `OTEL_EXPORTER_OTLP_ENDPOINT=https://<your-domain>:4317` (open the port).
   The setup page has copy-paste snippets for each language, the OpenTelemetry Collector and Docker Compose.

## What you get
- **Services**: Apdex, requests/min, error rate, p50/p95 latency (from entry spans: SERVER/CONSUMER or no parent),
  language and version (from `telemetry.sdk.language` and `service.version`).
- **Service page**: Apdex with an editable target T per service (default 500 ms), **time per request by layer**
  (application code, database, cache, external calls, messaging), response time, throughput, error rate, deployment
  markers on every chart, transactions by total time, databases and external services called (with p95 and errors),
  instances (`host.name`), slowest database queries, recent and slowest traces, open errors.
- **Service map**: services and what they call (other services, databases, caches, external hosts, queues).
- **Trace waterfall** across services with attributes, SQL and exceptions per span, plus **logs in context**: every log
  line that carries the trace id.
- **Errors inbox**: exceptions grouped by service + type + message; resolve or ignore; a resolved error that happens
  again is **reopened**. The error page shows the logs of its latest trace.
- **Deployments**: a new `service.version` is recorded automatically; CI can add one with
  `POST /v1/deployments` and the ingest key (`{"service","version","revision","description"}`).
- **App metrics** (OTLP metrics) in the `Metric` source of the query language and dashboards.
- **Alerts**: *App error rate above %*, *App p95 latency above ms*, and **anomaly** rules on p95, error rate or throughput.

## Logs on the trace page

A log line is linked to a trace when it carries the trace id: OTLP logs written while the request runs (in .NET, any
`ILogger` call inside the request; the auto-instrumentation sends them by default) or JSON log lines with a
`trace_id` field. If a request logs nothing, often because `appsettings.json` sets `Microsoft.AspNetCore` to
`Warning`, the trace page shows instead what the service and its container (same name, case ignored) logged a few
seconds before and after, labelled as "at the same time".

## Live view

Pick **Live** in the time range picker on APM, Traces or the service map. The page keeps a server-sent event stream
open (`GET /api/v1/apm/live`) and refreshes within about a second of new spans being stored (measured: 0.8 s from the
app's export to the row on screen). If something in between blocks the stream, the page still refreshes every 30 s.

What is left of the delay is the app's own exporter: OpenTelemetry SDKs batch spans and send them every **5 seconds** by
default. For a near-instant Live view, shorten that in the app's environment:

```yaml
OTEL_BSP_SCHEDULE_DELAY: "1000"        # send spans every second (default 5000 ms)
OTEL_METRIC_EXPORT_INTERVAL: "15000"   # runtime metrics every 15 s (default 60 s)
```

A gateway nginx in front of CloudGuard needs nothing extra: the stream's `X-Accel-Buffering: no` header turns off its
buffering. Other proxies must not buffer `text/event-stream` responses and should allow an idle read of at least 30 s
(a keep-alive comment is sent every 15 s).

## Query language, dashboards and SLOs
- **Query** (CGQL), e.g. `SELECT percentile(duration, 95) FROM Transaction FACET service TIMESERIES SINCE 6 hours ago`.
  Sources: Transaction, Span, Log, HostSample, Metric, PageView, Check.
- **Dashboards**: widgets are CGQL queries (line, area, bar, pie, number, table). Without `SINCE` a widget follows the
  global time picker.
- **SLOs**: availability (APM), latency (APM, under N ms) or uptime (monitor) targets over 1–90 days, with SLI, error
  budget left and 1 h / 6 h burn rate. An **SLO burn** alert rule fires when both the last hour and the last 5 minutes
  burn faster than the threshold (default 14.4x).
- **Anomaly** rules learn a baseline from the same hour of the day over the last 7 days (falling back to the last 24 h)
  and fire on a deviation, with low / medium / high sensitivity.

## Browser monitoring (RUM)
**Browser → Create browser key** (public, `cgb_…`, can only send page data, optionally limited to your domains), then:
```html
<script src="https://<your-domain>/api/v1/rum.js" data-key="cgb_..." data-app="shop" defer></script>
```
You get page views, sessions, Core Web Vitals at p75 (LCP, INP, CLS, FCP, TTFB) with Google's ratings, page load
time, slowest pages, JavaScript errors and the device split. No cookies; query strings and fragments are never sent.
Browsers only send to an HTTPS address with a trusted certificate.

## Not included
Continuous profiling and native mobile crash reporting are not built; mobile apps can send traces through the
OpenTelemetry Swift/Android SDKs.

## Limits and privacy
- 8 MB per request (gzip supported, decompression capped), 20 000 spans per request, 1 200 requests/min per org.
- Spans are kept **7 days** (`CG_SPAN_RETENTION_DAYS`). Spans older than that or more than 1 h in the future are rejected
  and reported in `partial_success`.
- Span attributes and SQL text are stored as sent. Configure your SDK not to record passwords or personal data.

# Incident explainer
Every alert page has **What happened**: CloudGuard looks at the 30 minutes before the alert until it resolved and
correlates server metrics (vs the previous 24 h), container events (exit 137, restart loops), error/warning log lines
(grouped by pattern), database/service health, uptime check errors, APM exceptions and slow queries, and related
alerts. It returns a timeline, up to three likely causes with evidence and confidence, and concrete fixes. Known
signatures include disk full, out of memory, too many DB connections, connection refused, timeouts, TLS, permissions,
port conflicts and deadlocks.

**Explain with AI** (optional, operators and above): set `CG_ANTHROPIC_API_KEY` (and optionally `CG_AI_MODEL`, default
`claude-opus-5-5`). The rules-based report, not raw data, is sent to the Claude API with server-side model fallback
enabled, and the summary is stored with the alert. Log excerpts are treated as untrusted data in the prompt.

# Log search
**Log search** searches all containers on all servers at once over the 7-day window: text contains (case-insensitive,
trigram index), level (detected from the line), server, time range, with level and container facets. Every uploaded
chunk is indexed (up to 20 000 lines per chunk); index rows are deleted with the same UTC-day retention as the files.
