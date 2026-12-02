# Sevyn ID signup API (handle picker backend)

Small stdlib-only Python service behind the signup page (`web/signup/`).
It is the first piece of the custom Sevyn ID web app: the picker is
self-contained here and in `web/signup/`, so the later full web-app
rebuild (deferred until the SevynOS desktop is almost complete) can grow
from it or replace it — no shared app scaffolding was built for that
rebuild.

## What it does

- `GET /api/availability?handle=` — real-time handle check: the guard's
  rules (lowercase, charset, exact-match `RESERVED` set) plus a Zitadel
  `ListUsers` `UserNameQuery` (bare handle, and `<handle>@` to catch
  email-usernames from the stock Login V2 flow). Returns only
  available/taken + a short reason.
- `POST /api/signup` — creates the user via Zitadel v2
  (`POST /v2/users/human`, explicit `username`) and sends the email
  verification code. The handle guard runs on this call as the final
  enforcer (it arbitrates the race where two people grab the same
  handle); its forwarded 400 reason is passed straight through to the
  page instead of a generic error.
- `POST /api/signup/verify`, `POST /api/signup/resend` — the emailed
  6-character code, and re-sending it.

The Zitadel admin PAT lives server-side only (`ZITADEL_PAT_FILE`, mode
600) — the browser never sees it and never talks to Zitadel directly.
No secret, password, or verification code is ever logged.

## Rate limits (per client IP, fixed windows)

Availability 30/min, signup 5/hour, verify 10/10min per user, resend
5/hour per user. A public availability endpoint must not let anyone
enumerate handles freely; the guard + Zitadel remain the real
enforcement.

## Deploy (box-local, like `zitadel-hooks`)

The service definition lives in `docker-compose.override.yml` on the
box (it mounts box-local secret paths, so it is not committed — same
as the hooks service):

```yaml
  signup-api:
    image: python:3.12-alpine
    restart: unless-stopped
    command: ["python3", "-u", "/signup/server.py"]
    environment:
      ZITADEL_PAT_FILE: /signup/admin.pat
      HOOKS_SERVER_PATH: /hooks/server.py
    volumes:
      - /opt/sevyn-id/signup-api/server.py:/signup/server.py:ro
      - /var/lib/docker/volumes/sevyn-id-zitadel-bootstrap/_data/admin.pat:/signup/admin.pat:ro
      - /root/sevyn-hooks/server.py:/hooks/server.py:ro
    networks:
      - sevynid
```

`HOOKS_SERVER_PATH` lets the service import the guard's live `RESERVED`
set instead of its embedded copy (the fallback for local dev). The
Caddy `/api/*` handle in `config/caddy/Caddyfile` routes the apex to
it; restart caddy after changing the Caddyfile.

## Local test

```sh
cd signup-api && python3 -m py_compile server.py
# full flow against a stub Zitadel: see the picker work notes
# (~/workspace/sevyn-id-mail/work/yasana-signup/ — PICKER_TESTS.md)
```
