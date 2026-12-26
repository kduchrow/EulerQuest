# OpenID Connect login (single sign-on)

Sign in with an existing OpenID Provider (Zitadel, Keycloak, Authentik, …) instead of a local
password. The instance stays fully usable without it: OIDC is off until `EULERQUEST_OIDC_ISSUER`
and `EULERQUEST_OIDC_CLIENT_ID` are set.

## How it works

EulerQuest uses the **Authorization Code flow with PKCE (S256)** and verifies the ID token itself
(RS256 against the provider's JWKS — pure Python, no extra dependency in the image).

```
Browser          EulerQuest server                      OpenID Provider
   |  GET /auth/oidc/login →                                |
   |  302  (state, nonce, code_challenge S256) ───────────> |  login + consent
   |                                                        |
   | <── 302 /auth/oidc/callback?code=…&state=… ─────────── |
   |  server: state einlösen, Code + code_verifier tauschen  |
   |          id_token prüfen (RS256, iss, aud, exp, nonce)  |
   | <── 302 /#oidc_code=<Einmalcode>  (nie das Token in der URL)
   |  POST /api/v1/oidc/exchange {code} → {token}
   |  → localStorage "mq_token" wie beim Passwort-Login
```

- `state`, `nonce` and the PKCE verifier are stored in `oidc_pending` (single use, 10 min TTL).
- The callback redirects to `/#oidc_code=…` (URL fragment — never sent to the server, not in
  access logs). The browser exchanges the one-time code (60 s TTL) via `POST /api/v1/oidc/exchange`
  for a normal session token.
- Failed callbacks redirect to `/#oidc_error=denied|failed|provider|rate`; details stay in the
  server log and the audit log (`oidc.callback`), never in the browser.
- ID token checks: only `RS256` (alg `none`/HS*/ES* are rejected before any key lookup),
  `iss`, `aud` (string or list), `exp`, `iat` (30 s leeway), `nonce`; an unknown `kid` triggers
  one JWKS refresh (at most once per minute), then the token is rejected.
- First login **provisions** a local account: username from `preferred_username` (fallback:
  email local part, then `spieler`), sanitized to `[a-z0-9_-]{2,24}`, collisions get a numeric
  suffix. Names listed in `EULERQUEST_ADMIN_USERS` are never handed out by provisioning.
  The account has no password — it can only sign in via the provider.
- Providers may keep profile claims out of the ID token (Zitadel does by default): when
  `preferred_username` and `email` are both missing, the server asks the provider's
  `userinfo_endpoint` with the fresh access token. A `sub` that does not match the ID token is
  rejected; an unavailable userinfo endpoint just falls back to the default name.
- Subsequent logins reuse the account via `oidc_identities(issuer, subject)`.
- **No automatic link to existing password accounts.** An existing account with the same username
  is never merged automatically (there is no email column to prove ownership) — the provider login
  gets a new account instead. Linking an existing account is a manual admin/DB action.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `EULERQUEST_OIDC_ISSUER` | – | Issuer URL, e.g. `https://auth.example.org` (discovery at `<issuer>/.well-known/openid-configuration`) |
| `EULERQUEST_OIDC_CLIENT_ID` | – | OIDC client id |
| `EULERQUEST_OIDC_CLIENT_SECRET` | – | Optional. Set → confidential client (`client_secret_basic` at the token endpoint). Empty → public client with PKCE only (`client_id` in the token request) |
| `EULERQUEST_OIDC_SCOPES` | `openid profile email` | Requested scopes |
| `EULERQUEST_OIDC_LABEL` | (UI string) | Button label, e.g. `Mit Zitadel anmelden` |
| `EULERQUEST_OIDC_REDIRECT_URI` | derived | Fixed callback URL. Default: `<scheme>://<Host>/auth/oidc/callback`, scheme from `X-Forwarded-Proto` (`https` only when the proxy sets it), otherwise `http` |
| `EULERQUEST_OIDC_AUTO_PROVISION` | `1` | `0` = only already linked accounts may sign in |

`MATHQUEST_OIDC_*` works as the legacy spelling of every variable (env aliasing).

## Registering the client at the provider (Zitadel example)

Create a project (e.g. `EulerQuest`) and a **Web** application:

- Type: *Web* (`OIDC_APP_TYPE_WEB`), auth method `client_secret_basic` (`OIDC_AUTH_METHOD_TYPE_BASIC`)
  — or *User Agent* (`OIDC_APP_TYPE_USER_AGENT`) with auth method `none` for a public client without secret.
- Grant type: *Authorization Code*; response type: *Code*.
- Redirect URI (exact): `http://<host>:8488/auth/oidc/callback`
  (+ `http://localhost:8488/auth/oidc/callback` for local tests).
- Logout: not used yet (logout is local only; `end_session` is a later step).
- **HTTP redirect URIs** (no HTTPS) require `devMode = true` on the Zitadel app. Prefer putting
  EulerQuest behind an HTTPS reverse proxy and keeping `devMode` off in production.
- Example: STORM on the same Zitadel instance uses `http://172.20.5.120:8080/auth/callback` with
  `devMode: true`.
- **Grant users the project:** create a project role (e.g. `eulerquest_user`) and assign it to every
  user who should sign in (`POST /management/v1/users/{id}/grants`). Without a membership in the
  project, Zitadel refuses to complete the authorization request (`membership not found`).

Then set in EulerQuest:

```dotenv
EULERQUEST_OIDC_ISSUER=https://auth.example.org
EULERQUEST_OIDC_CLIENT_ID=<client-id>
EULERQUEST_OIDC_CLIENT_SECRET=<client-secret>
EULERQUEST_OIDC_LABEL=Mit Zitadel anmelden
```

Restart the container (`docker compose up -d`) — discovery and JWKS are cached in the `meta`
table (24 h) and refreshed on demand.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/auth/providers` | `{"oidc": {"enabled": bool, "label": "…"}}` for the login screen |
| GET | `/auth/oidc/login` | 302 to the provider (or 404 when OIDC is off) |
| GET | `/auth/oidc/callback` | Provider redirect target: verifies and answers `302 /#oidc_code=…` |
| POST | `/api/v1/oidc/exchange` | `{"code": "…"}` → `{"token": "…"}` (one-time code, 60 s) |

## Rate limits

`/auth/oidc/login` 20/min per IP, `/auth/oidc/callback` 30/min per IP, `/api/v1/oidc/exchange`
30/min per IP (shared public-endpoint limiter in `server.py`).

## Database

| Table | Columns |
|---|---|
| `oidc_pending` | `state` (PK), `nonce`, `verifier`, `redirect_uri`, `created_at` — 10 min TTL |
| `oidc_identities` | `issuer`, `subject` (PK together), `user_id`, `created_at` |
| `oidc_codes` | `code` (PK), `token`, `created_at` — 60 s TTL, deleted on first exchange |

Created by `app/oidc.py:ensure_schema()` through the module schema list in `db.py`.

## Limits / possible follow-ups

- No account linking UI yet (only provisioning + reuse by `sub`).
- No provider-driven logout (`end_session_endpoint`) and no token refresh (the local session token
  has the usual `EULERQUEST_SESSION_DAYS` lifetime; signing in again through the provider if the
  provider session is still active is a single click).
- No Zitadel project-role → admin mapping yet; admins remain `EULERQUEST_ADMIN_USERS`.
- Behind the Home Assistant ingress the callback path includes the ingress prefix (`/api/hassio_ingress/<token>/…`),
  which is not supported by the derived redirect URI — use `EULERQUEST_OIDC_REDIRECT_URI` only where
  the prefix is stable, otherwise use the direct port as for PWA installs.

---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [API (v1)](api.md)
