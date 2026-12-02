# Sevyn ID landing page (sevynid.com)

Static single-page site for Sevyn ID — one account for everything in SevynOS.
No build step, no JavaScript framework, no webfonts: one `index.html` with
inline CSS and a small theme script.

## What it is

- **Hero:** "One account. Everything SevynOS." + the honest status —
  in development, signup isn't open yet. No signup form, no waitlist.
- **Sections:** 3-step flow (set up → create your ID → signed in everywhere),
  your handle, messages & calls, private by design, "Handles now. Inbox
  later.", "Right now" status, footer with real links only (GitHub, sevynos.org).
- **Email-first:** users sign in with their email, never with the
  `@handle:sevynid.com` address — the handle is shown as your identity, not
  as something to type.
- **Product-only:** the page names no backend components.

## Login page (`login/`)

The custom login: `https://sevynid.com/login/` — handle or email +
password, one black button, same B&W neutral as the picker. It talks
to the login API (`login-api/`, same origin at `/api/login/*`); the
page never touches Zitadel directly.

- **Direct visit** (no auth request): signs in, sets the HttpOnly
  session cookie, shows "You're signed in" with a link to Mail.
- **With `?authRequest=V2_…`** (an OIDC flow, e.g. SevynOS
  onboarding): validates the request on load, shows which app is
  asking ("Sign in to SevynOS"), and after the password check
  redirects the browser to Zitadel's callback URL — for SevynOS the
  loopback URL the shell watches for. A missing or expired request
  shows a clear error instead of stock Login V2's bare 400.
- **Register link** points at the picker with the request carried
  along (`/signup/?authRequest=…`); the picker hands back to
  `/login/?authRequest=…` after signup. A wrong password and an
  unknown handle show the same generic error.
- Passkeys, MFA, and password reset are later slices — the page does
  not fake them.

Design + rollout (staged cutover per application, stock login stays
live until the custom one is proven against the SevynOS flow):
`~/workspace/sevyn-id-mail/work/sevyn-id-webapp/DESIGN.md`.

## Theme

Light is the default. The page follows the visitor's system preference
(`prefers-color-scheme`), and the header toggle overrides it — the choice is
saved in `localStorage` (`sevynid-theme`). Tokens come from the SevynOS
layout manifest (dark bg `#06080F`, light bg `#F2F2F7`, violet `#5B5BD6` /
`#8B8BFF`).

## Serving

Caddy serves this directory as static files: `config/caddy/Caddyfile` has a
`file_server` with `root * /srv/web` on the apex handle, and
`docker-compose.yml` mounts `./web:/srv/web:ro` into the caddy service. The
two `.well-known` handles stay first, so Matrix federation delegation is
untouched. The page goes live with the stack deploy.

## Signup page (`signup/`)

The handle picker: `https://sevynid.com/signup/` — pick a handle (shown
as `<handle>@sevynid.com`), separate from your personal email, with
real-time availability as you type, then a verification code to your
email. One `index.html`, no build step, same pattern as this page;
B&W neutral (`#FAFAFA` / ink `#14141A`, black button). It talks to the
signup API (`signup-api/`, same origin at `/api/*`); the page never
touches Zitadel directly. The landing page's "Right now" card links
here. Stock Zitadel Login V2 cannot do this — its register form
hardcodes username = email and has no availability check — which is
why the picker exists. It is the first piece of the custom Sevyn ID
web app (full rebuild deferred until the SevynOS desktop is almost
complete).

## Preview locally

```sh
cd web && python3 -m http.server 8000
# open http://localhost:8000
```
