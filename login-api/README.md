# Sevyn ID login API (custom login page backend)

Small stdlib-only Python service behind the login page (`web/login/`).
It is the second piece of the custom Sevyn ID web app: the login page
signs users in with handle/email + password against Zitadel's Sessions
API, and completes an OIDC auth request (the SevynOS onboarding flow)
via `OIDCService.CreateCallback`. Design:
`~/workspace/sevyn-id-mail/work/sevyn-id-webapp/DESIGN.md`.

## What it does

- `GET /api/login/auth-request?authRequest=` — validates an OIDC
  auth request (`GET /v2/oidc/auth_requests/{id}`) and returns the
  client id, redirect URI, login hint and prompt, so the page can
  show which app is asking ("Sign in to SevynOS") and fail fast with
  a clear error when the request has expired — instead of stock Login
  V2's bare 400. A bad/expired id returns 404 `expired`.
- `POST /api/login` — creates a session in one call
  (`POST /v2/sessions`, user + password checks together) and then:
  - with `authRequest`: finalises it
    (`POST /v2/oidc/auth_requests/{id}`, `{session: …}`) and returns
    `{"callbackUrl"}` — the page redirects the browser there, which
    for SevynOS is the loopback URL the shell watches for;
  - without: sets an HttpOnly session cookie (`sevynid_session`,
    Secure, SameSite=Lax, 30 days) and returns the display name and
    login name. The account page (later slice) reads the session
    from that cookie.
  - A wrong password and an unknown handle return the SAME generic
    error (`401 "Incorrect handle or password."`) — the page never
    reveals whether a handle exists.
- `POST /api/login/logout` — terminates the session from the cookie
  (`DELETE /v2/sessions/{id}` with the session token) and clears the
  cookie.

The Zitadel admin PAT lives server-side only (`ZITADEL_PAT_FILE`, mode
600) — the browser never sees it and never talks to Zitadel directly.
No secret, password, or session token is ever logged.

**Open question (DESIGN.md §3):** the finalise call's docs say the
authorization header must be "from an account which is permitted to
finalize the Auth Request through the `IAM_LOGIN_CLIENT` role". The
admin PAT is used here, as in `signup-api/`; whether it qualifies is
proven live (Step 2 of the rollout) — if it 403s, the fix is a
dedicated login-client service user + PAT mounted into this service
only, not a redesign.

## Rate limits (per client IP, fixed windows)

Login 10/min per IP and 5/10min per login name, auth-request 30/min,
logout 30/min. Zitadel also delays failed-password responses up to
10 s by default; the Zitadel call timeout here is 30 s.

## Deploy (box-local, like `zitadel-hooks` and `signup-api`)

The service definition lives in `docker-compose.override.yml` on the
box (it mounts box-local secret paths, so it is not committed — same
as the hooks and signup services):

```yaml
  login-api:
    image: python:3.12-alpine
    restart: unless-stopped
    command: ["python3", "-u", "/login/server.py"]
    environment:
      ZITADEL_PAT_FILE: /login/admin.pat
    volumes:
      - /opt/sevyn-id/login-api/server.py:/login/server.py:ro
      - /var/lib/docker/volumes/sevyn-id-zitadel-bootstrap/_data/admin.pat:/login/admin.pat:ro
    networks:
      - sevynid
```

The Caddy `/api/login/*` handle in `config/caddy/Caddyfile` routes the
apex to it (before the `/api/*` handle, so login calls never reach
`signup-api`); restart caddy after changing the Caddyfile.

**Not deployed by this slice.** The PR carries the page, the service,
and the Caddy handle; nothing is applied to the live box and no
Zitadel application setting changes until the custom login is proven
against the SevynOS flow (DESIGN.md §5).

## Local test

```sh
cd login-api && python3 -m py_compile server.py
# full flow against a stub Zitadel: see the webapp work notes
# (~/workspace/sevyn-id-mail/work/sevyn-id-webapp/ — test-login.py)
```
