# Deployment & operations

## Services (`docker-compose.yml`)
| Service | Role |
|---|---|
| nginx | TLS termination, HTTP→HTTPS, rate limits (auth 20/min, api 30/s per IP), routes `/api` → api, `/` → web |
| web | Next.js standalone server |
| api | FastAPI (uvicorn, 2 workers), serves agent downloads at `/api/v1/agent/install.sh`, `install.ps1` and `kubernetes.yaml`; OTLP/HTTP at `/v1/*` |
| otlp-grpc | OTLP/gRPC receiver; nginx terminates TLS on port 4317 and forwards to it |
| worker | Celery worker running jobs |
| scheduler | Celery beat: alert eval (1 min), stale status (1 min), log retention (hourly), metric retention, token cleanup, subscription reconcile |
| migrate | one-shot `alembic upgrade head` |
| postgres, redis | on the `internal` network only (no host ports) |

Container logs of the stack itself use json-file rotation (10 MB × 3).

## TLS (Let's Encrypt)
`install-server.sh` uses `certbot --standalone` with a deploy hook that copies renewed certs into
`infra/nginx/certs/` and reloads nginx. Certbot's systemd timer handles renewal. Webroot mode also works:
`/.well-known/acme-challenge/` is served from the `certbot-www` volume.

## TLS with your own certificate
If you already have a certificate for the domain (or a wildcard such as `*.example.com`):
1. Put the certificate **followed by the intermediate/chain certificates** in `infra/nginx/certs/fullchain.pem`
   (`cat your_domain.crt intermediate.crt > fullchain.pem`) and the private key in `infra/nginx/certs/privkey.pem`
   (`chmod 600`). The key must be unencrypted (no passphrase).
2. Check they belong together — both commands must print the same value:
   `openssl x509 -in fullchain.pem -noout -pubkey | sha256sum` and `openssl pkey -in privkey.pem -pubout | sha256sum` (works for RSA and EC keys).
3. `docker compose restart nginx` (or run `scripts/install-server.sh`, which skips Let's Encrypt when the files exist).
Renew it yourself before it expires; uptime checks on the CloudGuard URL warn 14 days ahead.

If `docker compose` says "requires buildx plugin" / "the --mount option requires BuildKit", the server has the
distribution's Docker without buildx: install `docker-buildx-plugin` from Docker's apt repository (the install script
does this), or build once with `DOCKER_BUILDKIT=1 docker build ...` and start with `docker compose up -d --no-build`.

## Behind another reverse proxy (gateway nginx, load balancer)
Point the gateway at CloudGuard's **HTTPS** port (`CG_HTTPS_PORT`, e.g. 8443) with `https://`; the HTTP port only
redirects. In `.env` set `CG_PUBLIC_URL` to the address people use (e.g. `https://monitor.example.com`, no port) and
`CG_TRUSTED_PROXIES` to the gateway's IP as CloudGuard sees it, so rate limits and the audit log use the visitor's IP.
Then `docker compose up -d`.

```nginx
upstream cloudguard { server 192.168.10.45:8443; keepalive 16; }
server {
    listen 443 ssl;
    server_name monitor.example.com;
    ssl_certificate     /path/fullchain.pem;
    ssl_certificate_key /path/privkey.pem;
    client_max_body_size 50M;
    location / {
        proxy_pass https://cloudguard;
        proxy_ssl_server_name on;
        proxy_ssl_name monitor.example.com;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_buffering off;
        proxy_read_timeout 300s;
    }
}
```
OTLP/gRPC (4317) is not passed through such a gateway; apps should use `http/protobuf` to the public URL.

## Firewall
Allow inbound 80/tcp and 443/tcp (plus SSH), and 4317/tcp only if apps send OTLP over gRPC (`CG_OTLP_GRPC_PORT`). Monitored servers only need outbound HTTPS to the platform.
```bash
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
```

## Upgrade
```bash
scripts/backup.sh
git pull && docker compose up -d --build   # migrate runs before api starts
```
## Rollback
`git checkout <previous tag> && docker compose up -d --build`. If the new version applied a migration that
the old code cannot use, restore the pre-upgrade backup with `scripts/restore.sh`.

## Monitoring the platform
- `GET /api/v1/health` (liveness), `GET /api/v1/ready` (DB + Redis).
- `GET /api/v1/internal/metrics` (request counters, platform-admin session required) is blocked at nginx; reach it on the internal network if you want to scrape it.
- Platform admin page `/admin` shows orgs, servers, and the last result of every background job.

## Edition
Docker Compose runs the **company edition** by default (`CG_EDITION=company`): one company, no billing, invitation-only.
See [COMPANY_EDITION.md](COMPANY_EDITION.md).

## Turning it into SaaS later
Set `CG_EDITION=saas`, `CG_BILLING_PROVIDER=stripe`, `CG_STRIPE_SECRET_KEY`, `CG_STRIPE_WEBHOOK_SECRET`, load prices and Stripe price
ids with `plans-sync`, point a Stripe webhook at `https://<domain>/api/v1/billing/webhook`, configure SMTP, and
open public signup. Tenancy, plan limits, trials, and 402 enforcement are already built in. Use S3 storage
(`CG_STORAGE_BACKEND=s3`) for scale.
