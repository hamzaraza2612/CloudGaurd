# Uptime, alert channels, status page, services

## Uptime monitors (Uptime → Add monitor)
- **HTTP(S)**: method, expected status (`200-399`, `200,301`, `2xx`), optional "must contain" keyword (first 1 MB of the body),
  interval (minimum 30 s), timeout, and how many failures in a row mark it **down**. For HTTPS, the certificate expiry
  and issuer are recorded on every check.
- **TCP**: `host:port` connect check (databases, SMTP, SSH…).
- Checks run from the CloudGuard server (Celery job every 20 s, 16 in parallel). History is kept 30 days.
- **SSRF protection**: by default only public addresses can be checked. On an internal deployment set
  `CG_ALLOW_PRIVATE_TARGETS=true` in `.env` to monitor intranet hosts and private IPs.
- Default alert rules: *Website or endpoint down* (critical) and *TLS certificate expiring* (warning, monitor's
  "warn days before expiry" setting, default 14).

### Multi-step API checks
Type **Multi-step API check**: up to 10 HTTP requests run in order, each with its own method, headers, body, expected
status and required text. Save a value from a response and reuse it later as `{{name}}` (in the path, query, headers or
body, never the host): `token = json:access_token`, `id = regex:order-(\d+)`, `loc = header:Location`. Every step's
address passes the same private-network guard as single checks. The check fails at the first failing step and says which.

## Alert channels (Alert channels)
Each channel has a minimum severity and can also send "resolved" messages. Secrets are encrypted at rest (Fernet,
key derived from `CG_SECRET_KEY`) and masked in the UI. **Send test** checks delivery; the last error is shown.

| Channel | You need |
|---|---|
| Slack | Incoming webhook URL |
| Telegram | Bot token from @BotFather, and the chat/group id the bot is in |
| WhatsApp | Meta WhatsApp Business **Cloud API**: access token, phone number id, recipient numbers (`+92…`, comma separated). For recipients who have not messaged your number in the last 24 h, Meta only delivers **approved templates**: create one with a single body parameter and set its name and language. |
| Email | One or more addresses (comma separated). Uses the server's SMTP settings (`CG_SMTP_HOST`, `CG_SMTP_PORT`, `CG_SMTP_USER`, `CG_SMTP_PASSWORD`, `CG_SMTP_FROM` in `.env`). |
| SMS | A **Twilio** account: Account SID (`AC…`), auth token, a Twilio phone number as sender, and recipient numbers in `+92…` format. |
| Webhook | Any HTTPS URL. JSON body; header `x-cloudguard-signature: sha256=<hex HMAC of body with the signing secret>`. The secret is generated and shown once if you leave it empty. |

Delivery happens after the alert is committed; a failing channel never blocks alerting or other channels.

### WhatsApp: what the access token is and how to get one
The **access token** is the password CloudGuard uses to call Meta's WhatsApp Cloud API on behalf of your WhatsApp
Business number (it is sent as `Authorization: Bearer <token>` to `graph.facebook.com`). You need three things:

1. **An app**: go to developers.facebook.com → *My Apps* → *Create app* → type *Business* → add the **WhatsApp** product.
2. **Phone number id**: *WhatsApp → API Setup* shows a test number and its **Phone number ID** (a long number, not the
   phone number itself). For production, add your company number there.
3. **Access token**:
   - *Temporary* (testing only): the token on the API Setup page. It expires after **24 hours**.
   - *Permanent* (production): business.facebook.com → *Business settings → Users → System users* → *Add*
     (role Admin) → *Add assets*: your app (full control) and WhatsApp account → *Generate new token*, choose the app,
     tick `whatsapp_business_messaging` and `whatsapp_business_management`, expiry *Never*. Copy it once; it is not shown again.
4. **Template** (needed to reach people who have not messaged your number in the last 24 hours): *WhatsApp → Message
   templates → Create*, category *Utility*, body with one parameter, e.g. `CloudGuard alert: {{1}}`. Wait for approval,
   then enter its name and language (e.g. `en_US`) in the channel.

In CloudGuard: **Alert channels → Add → WhatsApp**, paste the token and phone number id, add recipients as `+923001234567`
(comma separated), then press **Send test**. The token is stored encrypted and shown masked afterwards.

### SMS with Twilio (step by step)
1. Sign up at twilio.com, verify your own number and add credit (trial accounts can only text verified numbers).
2. **Phone Numbers → Buy a number** with SMS capability. That number is the sender ("From").
3. On the Console home page copy the **Account SID** and **Auth token**.
4. In CloudGuard: **Alert channels → Add channel → SMS**, paste them, add recipients, **Send test**.
5. Pakistan and some other countries need a registered sender ID or a number from an allowed country: check Twilio's
   country page if the test says the message was blocked.

The first enabled SMS channel is also used to text people paged by an escalation policy (their number is set in
**Profile & security → Mobile number**). Other SMS gateways can be used through a signed webhook.

## Maintenance windows (Alerting → Maintenance)
Start one before planned work (now for 30 min – 8 h, or scheduled with a start and end, up to 30 days). It covers
everything, one host, one uptime check or one APM service. While it is active alerts are **still recorded** (marked
"muted by maintenance window") but no channel is notified and nobody is paged. If an alert is still open when the window
ends, escalation starts then. **End now** finishes it early. Operators and above can create windows.

## Snooze
On an open alert, **Snooze** (30 min – 24 h) pauses paging for that one alert; it resumes automatically if the alert is
still open. **Cancel snooze** resumes it at once. Acknowledging stops paging for good.

## On-call and escalation (Alerting → On-call)
**Schedules** rotate the pager between people daily or weekly at a handoff time in the schedule's time zone (DST-safe).
Add **overrides** for holidays or swaps. "On call now" shows who holds the pager.

An **escalation policy** is a list of steps. Each step waits a number of minutes and then pages its targets: a person,
whoever is on call in a schedule, or an alert channel. Paging stops as soon as someone **acknowledges** or the alert
resolves. The whole list can repeat up to 10 times. Each policy has a minimum severity (default critical), and one policy can
be the **default** for all rules; **Alert rules → Paging** chooses another per rule.

People are paged in the app, by **email** (needs SMTP) and by **SMS** (needs a mobile number in their profile and an SMS
channel). Every page is listed in the alert's history with who was reached and anything that failed.

Example: step 1 immediately → on call in "Primary"; step 2 after 10 min → team lead; step 3 after 20 min → #ops Slack.

## Public status page
Uptime → *Public status page*: choose an address (`/status/<slug>`), title and description. It lists monitors marked
"show on status page" with current state, 30 daily uptime bars and incidents of the last 14 days. It never shows URLs,
hosts or error messages.

## Databases and services (agent)
On a monitored server:
```bash
sudo cloudguard-agent service-add postgres --name main --host 127.0.0.1 --port 5432 --user cloudguard --password-file /etc/cloudguard/pg.pass
sudo cloudguard-agent service-add mysql --name shop --host 127.0.0.1 --user cloudguard --password-file /etc/cloudguard/mysql.pass
sudo cloudguard-agent service-add redis --name cache --host 127.0.0.1 --port 6379 [--password-file /etc/cloudguard/redis.pass]
sudo cloudguard-agent service-add nginx --name edge --url http://127.0.0.1/nginx_status
sudo cloudguard-agent service-test
sudo systemctl restart cloudguard-agent
```
Use a read-only monitoring user (PostgreSQL: `pg_monitor` role; MySQL: `PROCESS, REPLICATION CLIENT`). MySQL and
PostgreSQL checks use the `mysql`/`psql` client on the host; Redis and Nginx need nothing extra. Nginx needs
`stub_status` enabled. Credentials stay in `/etc/cloudguard/agent.json` (mode 600) and are never sent to CloudGuard.
Metrics (connections vs max, queries/commits per second, cache hit %, slow queries, longest query, memory, ops/s…)
show on the server page; the *Database or service down* rule alerts after 60 s of failed checks.

## Container events
Every agent snapshot is compared with the last one: started, stopped (with exit code; 137 = killed, usually OOM),
restarted, removed. Shown on the server page and used by the incident explainer.
