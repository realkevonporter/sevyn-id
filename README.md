# Sevyn ID — one account for everything in SevynOS

SevynOS ID is the account system for SevynOS: one account, created at setup,
that signs into every SevynOS service. The account's identifier is a
`@sevynid.com` handle — or the user's own email as an alternate login. The
Matrix homeserver is one service behind the ID, not the account itself.

**Status: pinned stack, not yet live (2026-11-30).** The Compose stack is
complete and pinned (Zitadel v4.20.6, MAS 1.30.0, Synapse v1.166.0) with
rendered configs and a box runbook. Nothing is provisioned yet, no DNS has
been changed, and no real user exists. Nothing goes live until Kevon says so.
Dev scope while developing: just Kevon's account + one test account —
registration stays closed until he opens it.

## Locked decisions

- **Apple-ID model** — one account created at setup; a SevynOS email
  (`@sevynid.com`) or the user's own email; signs into every SevynOS service.
- **Matrix is a service behind the ID** — the homeserver (`@user:sevynid.com`)
  authenticates through the ID; it never owns accounts.
- **Email handles only, for now** — `@sevynid.com` is the ID, no inbox. A real
  email service is planned later and must be a flip-a-switch addition: the mail
  stack plugs in behind the existing handles with no rework to the account
  model, on a separate mail domain so abuse can't poison the ID domain.
- **Mobile bridge is Matrix federation** — Element X on iOS/Android talks to
  SevynOS users day one. No branded companion app now.
- **Openness wins every conflict; Rust is the SevynOS default; no Apple-style
  review gate.** One-person operation (Kevon + AI agents): the stack must be
  cheap, low-maintenance, self-hosted, and rebuildable from this repo on any
  OS, anytime.

## Recommended shape

```
  SevynOS setup / any service ── "Sign in with SevynOS ID" (OIDC) ──►
                         ┌─────────────────────┐
                         │  Zitadel (IdP)      │  owns users, passwords,
                         │  id.sevynid.com     │  handles, email verification
                         └──────┬──────────────┘
                                │ upstream OIDC
                         ┌──────▼──────────────┐
                         │  MAS                │  Matrix auth: sessions,
                         │  auth.sevynid.com   │  registration policy, tokens
                         └──────┬──────────────┘
                                │ delegated auth (MSC3861)
              ┌─────────────────▼──────────────┐
              │  Synapse (+ PostgreSQL)        │  Matrix IDs @user:sevynid.com
              │  matrix.sevynid.com            │  federation, rooms, E2EE
              └──────┬───────────────┬─────────┘
                     │               │ MatrixRTC
              Element X (iOS/Android)   LiveKit SFU + lk-jwt-service
              via federation            (Element Call voice/video)

  Edge: Cloudflare Tunnel (cloudflared) — the box's 80/443 are owned by
  Headscale, so Caddy listens on :8080 inside the Docker network only.
  Box: Docker Compose — Caddy + cloudflared + Postgres + Zitadel + MAS +
  Synapse + coturn. Only coturn publishes host ports (TURN is UDP).
  Outbound SMTP relay (verification/reset mail only — NOT an inbox)
  Future: mail stack on a SEPARATE domain, authenticating against Zitadel
```

Full detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Research behind it:
[docs/research/research-idp-homeserver.md](docs/research/research-idp-homeserver.md)
and
[docs/research/research-hosting-dns.md](docs/research/research-hosting-dns.md).

**Deployment target — DECIDED (Kevon, 2026-11-29):** the current KVM
bare-metal box (45.77.162.169) for now — no new provider, no new monthly
spend; the stack rebuilds from this repo on any OS anytime. Hetzner CX32
(~$8–10/mo), Vultr (~$20/mo) and Fly.io (~$25–35/mo) stay as documented
move-to options, not the plan. Shared-box caveat: the box also runs the 6 CI
runners + Headscale, so the ID stack shares CPU/RAM with them; it moves with
this repo when the box goes.

## Repo layout

```
README.md                  this file
docs/
  ARCHITECTURE.md          recommended shape, account model, mail design, build order
  dns-plan.md              proposed DNS record set (NOT applied) + well-known files
  runbook.md               box provisioning + deploy + first accounts, step by step
  research/                the two research tracks the architecture synthesizes
docker-compose.yml         pinned stack: Caddy + cloudflared + Postgres + Zitadel + MAS + Synapse + coturn
.env.example               every value the stack needs (copy to .env; never commit secrets)
scripts/
  render-configs.py        generates missing secrets into .env, renders runtime configs
config/
  caddy/Caddyfile          reverse-proxy routes (plain HTTP :8080; TLS ends at the Cloudflare edge)
  synapse/homeserver.yaml.template  homeserver config (stable MAS block, Synapse 1.136+)
  mas/config.yaml.template          Matrix auth config (Zitadel upstream OIDC)
  coturn/turnserver.conf.template   TURN relay config
  postgres/init.sh         creates the zitadel / mas / synapse roles + databases
dns/records.yaml           the DNS plan as code (proposed only — NOT applied)
```

The Compose file and the `config/` files are **pinned and deployable**: every
image is pinned to a version whose manifest was verified 2026-11-30, and the
templates render to working configs on the box. The rendered configs hold
secrets and are git-ignored — the repo holds templates only. LiveKit +
`lk-jwt-service` (Element Call voice/video) are intentionally not in the stack
yet — they land with the calls step, not here.

## Deploy (box)

See [docs/runbook.md](docs/runbook.md) — install Docker Compose, clone this
repo on the box, copy `.env.example` to `.env`, run
`scripts/render-configs.py`, bring the stack up in two phases (Zitadel first,
then MAS + Synapse once the Zitadel OIDC client exists), and create the first
two accounts. Nothing here deploys itself.

## Build order (small shippable pieces)

1. Repo scaffold — docs, Compose skeleton, DNS plan as code (done).
2. Pinned stack — Compose + rendered configs + runbook (this PR).
3. Provision the KVM box (Docker + Compose, harden, backups).
4. DNS — apply [docs/dns-plan.md](docs/dns-plan.md) (Tunnel shape).
5. IdP config + SevynOS branding; transactional-mail sender wired.
6. MAS + Synapse; Element X federation proof (phone ↔ server).
7. Signup-flow test end to end (setup-flow shape, verification, recovery).
8. Hardening + backup-restore drill before any real user is invited.
9. Nothing goes live for real users until Kevon says so.

## Open decisions (in order — one at a time, coordinator does NOT decide)

1. ~~Hosting shape~~ — DECIDED 2026-11-29: KVM box for now.
2. **IdP + homeserver pairing** — Zitadel + MAS + Synapse (recommended),
   Authentik fallback, Keycloak safe fallback.
3. **Server name = apex** (`@user:sevynid.com`, effectively permanent) vs
   `@user:matrix.sevynid.com`.
4. **Transactional-mail sender** (Resend/Mailgun/SES free tier) — needed
   before signup opens, not before build.
5. **Signup-flow rules** — handle charset/lowercase, reject `+tags`,
   launch registration policy (email-verified-only + CAPTCHA recommended),
   own-email handling.
6. **Future mail domain** — name + buy later, not now.

## License

GPL-3.0 — see [LICENSE](LICENSE).
