# Bulwark webmail — Sevyn Mail (Piece E)

Bulwark full edition 1.22.1, env-only config (see the `bulwark` service in
`docker-compose.yml`). No secrets live in this directory — the session
secret comes from `/opt/sevyn-id/.env` via a Compose secret, and the admin
password is set once in the admin console, never in git.

## Files

| Path | What it is |
|---|---|
| `branding/sevyn-wordmark-light.svg` | "Sevyn Mail" wordmark for light backgrounds ("Sevyn" #14141A, "Mail" #5B5BD6) |
| `branding/sevyn-wordmark-dark.svg` | "Sevyn Mail" wordmark for dark backgrounds ("Sevyn" #FAFAFA, "Mail" #8B8BFF) |
| `branding/sevyn-favicon.svg` | Violet rounded-square "S" — favicon + PWA icon source |
| `sevyn-theme/manifest.json` | Sevyn theme, v2 manifest (`tokens` / `derive` / `density` / `radii` / `typography`) |
| `sevyn-theme/theme.css` | The authoritative token set: `--color-*` under `:root` (light) and `.dark` (dark) |
| `sevyn-theme.zip` | Built bundle (`manifest.json` + `theme.css` at the root) for admin-console install |

The wordmarks follow the sevynid.com landing wordmark ("Sevyn" in text
colour, second word in accent violet), system font stack, weight 700.
`LOGIN_LOGO_MAX_WIDTH=230px` keeps the wide wordmark at a sensible size
on the login page (it otherwise renders in a 64×64 box).

Branding files reach the container through the compose mount
`./config/bulwark/branding:/app/public/branding:ro` — Bulwark resolves
`FAVICON_URL` / `*_LOGO_*_URL` paths relative to its `public/` dir
(docs: "Place your favicon file in the `public/branding/` directory").

## Deploy (after merge, on Kevon's word — a merge does NOT deploy)

1. **Tunnel first (BLOCKER — see work/piece-e/NOTES.md §5):**
   `mail.sevynid.com` has DNS but no Tunnel ingress rule yet, so it
   answers 404 with 0 bytes. Add the ingress rule
   (`mail.sevynid.com -> http://caddy:8080`) before expecting anything
   at `mail.sevynid.com`. This needs a Cloudflare credential that can
   write tunnel config — the one used so far 401s on it.
2. **Session secret** (once, on the box, never in git):
   `openssl rand -base64 32` → append `BULWARK_SESSION_SECRET=<value>` to
   `/opt/sevyn-id/.env` (600). Compose materialises it at
   `/run/secrets/bulwark-session-secret`. If the box's Compose rejects
   the `environment:` secret source, switch that secret to
   `file: ./.secrets/bulwark-session-secret` (same value, 600).
3. **First boot:** `docker compose up -d bulwark` (Caddy must also pick up
   the new `@mail` block — `docker compose up -d caddy` reloads it; the
   Caddyfile is bind-mounted, a recreate re-reads it). No `ADMIN_PASSWORD`
   is set in compose: take the setup token from
   `docker compose logs bulwark` and claim the admin console, then set
   the admin password there.
4. **Verify the mounts:** `docker compose exec bulwark ls /app/public/branding/`
   must list the three SVGs. If the path differs in the shipped image,
   adjust the mount target in compose (the env var values stay the same).
5. **Theme install (admin console, not a file path):** Bulwark loads
   themes from the admin console, not from disk. Upload
   `config/bulwark/sevyn-theme.zip` (Admin → Appearance/themes), preview
   it in both modes, and only set it as default / "Always on for
   everyone" after Kevon approves the preview (SCOPE.md §1.1 mockup bar).
   Rebuild the ZIP after any theme edit:
   `cd config/bulwark/sevyn-theme && python3 -c "import zipfile; ..."`
   (or `zip ../sevyn-theme.zip manifest.json theme.css`).
6. **SSO acceptance test:** fresh browser → sign in at sevynid.com →
   open mail → inbox with no second login; reverse direction too.
   Also confirm the JMAP path works: the browser must reach
   `https://mail.sevynid.com/.well-known/jmap` (Caddy → stalwart:8080).

## JMAP shape (why it looks like this)

The browser talks JMAP directly to Stalwart (Bulwark Architecture doc),
so `JMAP_SERVER_URL` must be browser-reachable. This deployment has no
public Stalwart host (its :8080 is internal-only, its :443 serves a
self-signed cert), so the public URL is this same origin
(`https://mail.sevynid.com`) with Caddy proxying `/jmap/*` +
`/.well-known/jmap` to `stalwart:8080`, and
`JMAP_INTERNAL_SERVER_URL=http://stalwart:8080` carries Bulwark's own
server-side requests over the Docker network. Neither side ever touches
Stalwart's self-signed :443. Fallback if the same-origin proxy fails at
deploy: `JMAP_SERVER_URL=https://stalwart:443` + `NODE_EXTRA_CA_CERTS`
pointing at Stalwart's cert/CA (Bulwark docs' documented path for
self-signed certs) — see work/piece-e/NOTES.md §3.

## Notes / limits

- `OAUTH_END_SESSION=false`: signing out of mail does not end the
  Zitadel session, so "Sign in with SSO" silently signs the same person
  back in while that session lives. Deliberate (SCOPE §1.2 carry-over).
- With Zitadel tokens, Bulwark's account Security tab (password / 2FA /
  app passwords via Stalwart `x:` methods) is inert — Zitadel cannot mint
  the Stalwart `security`/`settings` scopes. Users manage app passwords
  in Stalwart's own `/account` portal instead (DESIGN.md §1.4).
- The v2 manifest's structured `radii` / `typography` key shapes were not
  published with an example; Bulwark validates the manifest at install
  and refuses bad fields. `theme.css` carries the full token set
  regardless, so a dropped structured field cannot silently break the
  theme — the install step is the check.
- Theme preview / Kevon's mockup approval is a post-PR step (same
  design-first pattern as the landing page). No preview was faked here.
