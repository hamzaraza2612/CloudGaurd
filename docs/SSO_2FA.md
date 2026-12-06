# Two-factor authentication and single sign-on

## Two-factor authentication (TOTP)
Each person turns it on in **Profile & security → Set up two-factor authentication**: scan the QR code with Google
Authenticator, Microsoft Authenticator, 1Password or Authy, enter the 6-digit code and your password. You then get
**10 recovery codes**: save them. Each works once, for when the phone is lost. Turning 2FA on signs out your other sessions.

- Sign-in asks for the code after the password. A code can only be used once (replay protection), clocks may be ±30 s off.
- **New recovery codes** replaces the old set. **Turn off** needs your password and a current code.
- Using a recovery code sends you an email (when SMTP is set up).
- Lost phone and no codes: an owner can reset it on the server:
  `docker compose exec postgres psql -U cloudguard -d cloudguard -c "update users set totp_secret_encrypted=null, totp_enabled_at=null, totp_last_counter=null, recovery_codes=null where email='person@company.com'"`

**Require for everyone:** Settings → Security & sign-in → *Require two-factor authentication* (admins; you must have it
on yourself first). People without it are sent to their profile to set it up before they can use anything else. People
who sign in with SSO are exempt: the identity provider's own second step applies.

**Team** shows who has 2FA on.

## Single sign-on (OpenID Connect)
Works with Google Workspace, Microsoft Entra ID (Azure AD), Okta, Keycloak, Authentik and any OIDC provider.

1. In your provider, register a **web application** with this redirect URI (shown in Settings):
   `https://YOUR-CLOUDGUARD/api/v1/auth/sso/callback` — the host comes from `CG_PUBLIC_URL`.
2. Copy the client ID and secret into **Settings → Security & sign-in → Identity provider**, and the issuer URL:
   - Google: `https://accounts.google.com` (Google Cloud console → APIs & Services → Credentials → OAuth client ID → Web application)
   - Microsoft: `https://login.microsoftonline.com/<tenant-id>/v2.0` (Entra ID → App registrations → New registration → Web redirect URI; then Certificates & secrets)
   - Okta: `https://<your-org>.okta.com`
3. **Allowed email domains** (e.g. `yourcompany.com`): only these accounts may sign in. Strongly recommended for Google.
4. Optional **Create accounts on first sign-in** with a role (viewer/operator/admin). Without it, people must be invited first.
5. **Save provider** (CloudGuard checks the issuer's discovery document), then switch on *Single sign-on*.
   The sign-in page gets a "Sign in with single sign-on" button.
6. *Only allow single sign-on* turns password sign-in off for everyone except **owners**, so an owner can still get in if
   the provider is down.

How it works: authorization code flow with PKCE and a signed, 10-minute state cookie; the email comes from the
provider's userinfo endpoint and must be verified. The client secret is encrypted at rest and never returned.

Not supported: SAML (most SAML providers also offer OIDC), SCIM provisioning, group-to-role mapping.
