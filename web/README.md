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

## Preview locally

```sh
cd web && python3 -m http.server 8000
# open http://localhost:8000
```
