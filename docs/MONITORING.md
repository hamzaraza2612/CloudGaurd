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
The agent checks databases, brokers and web servers and reports their health and key numbers every collection
interval. Every check shows on the host page and on **Databases & services** (all hosts in one list), and the
*Database or service down* rule alerts after 60 s of failed checks. Container CPU, memory, restarts and logs of a
database that runs in Docker already show under Containers and on the Infra dashboard; the checks below add what only
the database itself knows (connections, queries per second, cache hit, blocked sessions, queue depth…).

| Kind | What it reports | Needs on the agent host |
|---|---|---|
| `postgres` | connections vs max, commits/s, rollbacks, deadlocks, cache hit %, longest query | `psql` (`apt install postgresql-client`) |
| `mysql` | connections vs max, queries/s, slow queries/min, buffer pool hit % | `mysql` (`apt install default-mysql-client`) |
| `mssql` | connections, batch requests/s, blocked processes, deadlocks/s, page life expectancy, buffer cache hit %, longest request, databases not online | `sqlcmd` (mssql-tools18, below) |
| `mongodb` | connections, ops/s, memory, WiredTiger cache, queued readers/writers, replica set role | `mongosh` |
| `redis` | clients, memory, ops/s, hit %, evicted keys | nothing |
| `rabbitmq` | messages ready and unacked, publish and deliver rate, consumers, queues with messages but no consumer, memory and disk alarms | nothing (management plugin, port 15672) |
| `nginx` | active connections, requests/s | nothing (`stub_status` enabled) |

### Databases in Docker on the same VM (development)
Use `--container <name>`: the agent looks up the container's current IP from Docker on every check, so no port has to
be published and a restart that changes the IP does not break the check. If the port is published on the host, use
`--host 127.0.0.1` instead.
```bash
sudo install -d -m 700 /etc/cloudguard
echo 'monitor-password' | sudo tee /etc/cloudguard/pg.pass >/dev/null && sudo chmod 600 /etc/cloudguard/pg.pass
sudo cloudguard-agent service-add postgres --name dev-postgres --container postgres --user cloudguard --password-file /etc/cloudguard/pg.pass
sudo cloudguard-agent service-add mongodb --name dev-mongo --container mongo --user cloudguard --password-file /etc/cloudguard/mongo.pass
sudo cloudguard-agent service-add mssql --name dev-mssql --container mssql --user cloudguard --password-file /etc/cloudguard/mssql.pass
sudo cloudguard-agent service-add redis --name dev-redis --container redis [--password-file /etc/cloudguard/redis.pass]
sudo cloudguard-agent service-add rabbitmq --name dev-rabbit --container rabbitmq --user cloudguard --password-file /etc/cloudguard/rabbit.pass
sudo cloudguard-agent service-test
sudo systemctl restart cloudguard-agent
```
`service-add` runs the check once and only saves it when it works (`--force` saves anyway). A container on the host
network has no own IP: use `--host 127.0.0.1`.

### Databases on their own VMs (production)
Two ways, both fine; the first is recommended:
1. **Install the agent on every database VM** (same install command as any host). You get the VM's CPU, memory, disk
   and network as well, and the check connects locally (`--host 127.0.0.1` or `--container <name>`).
2. **Check from another host** that can reach the database: `--host db1.internal --port 5432`. Use this for managed
   databases (RDS, Azure SQL, Atlas) where no agent can be installed.

Name each check after the database role (`orders-db`, `cms-sql`, `bus`) so the list reads well across environments.

### Monitoring users (read-only)
```sql
-- PostgreSQL
CREATE ROLE cloudguard LOGIN PASSWORD '...'; GRANT pg_monitor TO cloudguard;
-- MySQL
CREATE USER 'cloudguard'@'%' IDENTIFIED BY '...'; GRANT PROCESS, REPLICATION CLIENT ON *.* TO 'cloudguard'@'%';
-- SQL Server
CREATE LOGIN cloudguard WITH PASSWORD = '...'; GRANT VIEW SERVER STATE TO cloudguard; GRANT VIEW ANY DEFINITION TO cloudguard;
```
MongoDB: `db.getSiblingDB("admin").createUser({user: "cloudguard", pwd: "...", roles: [{role: "clusterMonitor", db: "admin"}]})`.
RabbitMQ: `rabbitmqctl add_user cloudguard '...'`, `rabbitmqctl set_user_tags cloudguard monitoring`,
`rabbitmqctl set_permissions -p / cloudguard '' '' '.*'`; the management plugin must be on
(`rabbitmq-plugins enable rabbitmq_management`, the `-management` Docker image has it).

### Client tools (Debian/Ubuntu)
```bash
sudo apt install -y postgresql-client default-mysql-client
# mongosh and sqlcmd come from the vendors' apt repositories:
# https://www.mongodb.com/docs/mongodb-shell/install/   (package mongodb-mongosh)
# https://learn.microsoft.com/sql/linux/sql-server-linux-setup-tools   (package mssql-tools18, sqlcmd in /opt/mssql-tools18/bin)
```
SQL Server in a container uses a self-signed certificate, so the check trusts it by default; pass `--no-trust-cert` to
verify it. Passwords are read from the `--password-file` (mode 600) on each check; for `psql`, `sqlcmd` and `mongosh`
they are passed through the environment or a private temporary file, never on the command line. Credentials stay on
the host in `/etc/cloudguard/agent.json` and are never sent to CloudGuard. On Windows, SQL Server and IIS are checked
by the Windows agent (`docs/AGENT_INSTALLATION.md`).

## Container events
Every agent snapshot is compared with the last one: started, stopped (with exit code; 137 = killed, usually OOM),
restarted, removed. Shown on the server page and used by the incident explainer.
