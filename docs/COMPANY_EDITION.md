# Company edition (single company, no subscription)

CloudGuard ships one codebase with two editions, chosen by one setting in `.env`:

| `CG_EDITION` | For | What changes |
|---|---|---|
| `company` (default in Docker Compose) | One company running CloudGuard for its own servers | No plans, trials, billing or limits. Public sign-up is closed. The first account created becomes the owner and administrator. Everyone else joins by invitation from **Team**. Only one organization. |
| `saas` | Selling CloudGuard to many customers | Sign-up, plans, Stripe billing, plan limits, platform admin page. |

One codebase (rather than a fork) means every fix and feature reaches both editions.

## Fresh install
1. Set `CG_EDITION=company` in `.env` (it is already the default) and start the stack.
2. Open `https://<your-domain>`. With no users yet, you are sent to **Set up CloudGuard**.
   Enter your company name, your name, email and password. This account is the owner.
3. Add hosts from **Hosts & clusters → Add host**, and invite colleagues from **Team** with a role
   (Owner, Admin, Operator, Viewer).

## Existing install
Your users, servers and data stay as they are. After updating with `CG_EDITION=company`:
- the **Subscription** page and plan limits disappear;
- `/signup` shows "Sign-up is by invitation", so add new people from **Team**;
- the landing page goes straight to sign-in.

## Behaviour details
- `GET /api/v1/setup` (public) returns `{"edition": "company", "needs_setup": false}`.
- `POST /api/v1/auth/register` without an invitation is refused (403) once a user exists.
  The first registration is serialized with a database lock, so two people cannot both become the first owner.
- `POST /api/v1/organizations` is refused once an organization exists.
- All `/api/v1/billing/*` routes answer 404.
