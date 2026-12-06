# Security notes

- **Docker group = root-equivalent.** The agent user is in the `docker` group to read container logs/inventory. Treat the
  agent host credential accordingly; use `--no-docker` where container data is not needed.
- **Logs may contain secrets.** Container logs are stored as-is for 7 days. Avoid logging credentials; restrict who
  has viewer access; deletion after 7 days is enforced by the API (410) and the retention job.
- Passwords: Argon2id, min 10 chars; login/register/reset are rate limited (app + nginx).
- Sessions: HttpOnly, Secure, SameSite=Lax cookies; CSRF header required on unsafe methods; sessions revoked on password change.
- Tokens (enrollment, agent, invite, reset, verify) are stored only as SHA-256 hashes; enrollment tokens are single-use.
- Tenant isolation enforced server-side on every query; cross-tenant ids return 404. Tested in `test_tenancy_alerts_billing.py`.
- Security headers: HSTS, CSP, X-Content-Type-Options, frame denial. Log text is rendered as text only (ANSI stripped).
- Postgres/Redis are not exposed outside the Docker `internal` network. Containers run as non-root.
- Stripe webhooks: HMAC signature, 300 s tolerance, idempotent by event id.
- Keep `.env` at mode 600; never commit it. Rotate `CG_SECRET_KEY` by redeploying (invalidates sessions).
- Report issues privately to the maintainers.

## Two-factor authentication and SSO
TOTP 2FA with recovery codes, an organization-wide 2FA requirement, and OIDC single sign-on: see [SSO_2FA.md](SSO_2FA.md).
