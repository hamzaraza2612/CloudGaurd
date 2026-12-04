# APM, traces and errors (OpenTelemetry)

CloudGuard receives standard **OpenTelemetry** traces over OTLP/HTTP, so any language with an OTel SDK works, without a
vendor agent.

1. **APM → Connect an app → Create ingest key** (admins). The key (`cgk_…`) is shown once; it is stored as a SHA-256 hash.
2. Configure the app (example for any OTel SDK):
   ```bash
   OTEL_SERVICE_NAME=checkout-api
   OTEL_TRACES_EXPORTER=otlp
   OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
   OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://<your-domain>/v1/traces
   OTEL_EXPORTER_OTLP_HEADERS=authorization=Bearer cgk_...
   ```
   Python: `opentelemetry-instrument`, Node.js: `@opentelemetry/auto-instrumentations-node`, Java: the OTel java agent.
   The setup page has copy-paste snippets.

## What you get
- **Services**: requests/min, error rate, p50/p95 latency (from entry spans: SERVER/CONSUMER or no parent).
- **Service page**: latency and throughput charts, endpoints by total time, slowest database queries
  (`db.query.text`/`db.statement`), recent and slowest traces, open errors.
- **Trace waterfall** across services, with attributes, SQL and exceptions per span.
- **Errors inbox**: exceptions (`exception` span events) grouped by service + type + message with numbers/ids
  normalised, so one bug is one row. Resolve or ignore; a resolved error that happens again is **reopened**.
- **Alerts**: *App error rate above %* and *App p95 latency above ms* (per service or all), evaluated over at least
  5 minutes and only with 20+ requests, so quiet services don't flap.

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
