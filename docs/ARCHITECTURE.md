# SevynOS ID — Architecture

Status: synthesis of the two research tracks (2026-11-29), scaffolded into this
repo. Nothing built, nothing provisioned, no DNS written. Decisions are
Kevon's, one at a time — this doc records the recommended shape, not a
decision, except where marked DECIDED.

Sources: [research-idp-homeserver.md](research/research-idp-homeserver.md),
[research-hosting-dns.md](research/research-hosting-dns.md). DNS plan as code:
[dns-plan.md](dns-plan.md) and `../dns/records.yaml`.

## Locked requirements (designed to, not re-decided)

- Apple-ID model: one account created at setup — a SevynOS email
  (`@sevynid.com`) or the user's own email — signs into every SevynOS service.
- The Matrix homeserver is ONE service behind the ID, not the account itself.
- Email handles ONLY for now: `@sevynid.com` is the ID, no inbox. A real email
  service is PLANNED later and must be a flip-a-switch addition: the mail stack
  plugs in behind the existing handles with NO rework to the account model.
  Real mail, when it comes, lives on a separate mail domain so abuse can't
  poison the ID domain.
- Mobile bridge is Matrix federation: Element X on iOS/Android talks to SevynOS
  users day one. No branded companion app now.
- Openness wins every conflict; Rust is the default SevynOS language;
  no Apple-style review gate. One-man operation (Kevon + AI agents) — the stack
  must be operable by one person, low maintenance, self-hosted, cheap.

## Recommended shape

```
  SevynOS setup / any service ── "Sign in with SevynOS ID" (OIDC) ──►
                         ┌─────────────────────┐
                         │  Zitadel (IdP)      │  owns users, passwords,
                         │  auth.sevynid.com   │  handles, email verification
                         └──────┬──────────────┘
                                │ upstream OIDC
                         ┌──────▼──────────────┐
                         │  MAS                │  Matrix auth: sessions,
                         │  mas.sevynid.com    │  registration policy, tokens
                         └──────┬──────────────┘
                                │ delegated auth (MSC3861)
              ┌─────────────────▼──────────────┐
              │  Synapse (+ PostgreSQL)        │  Matrix IDs @user:sevynid.com
              │  matrix.sevynid.com            │  federation, rooms, E2EE
              └──────┬───────────────┬─────────┘
                     │               │ MatrixRTC
              Element X (iOS/Android)   LiveKit SFU + lk-jwt-service
              via federation            (Element Call voice/video)

  Edge: Cloudflare free proxy (Full strict) + Tunnel optional for origin hiding
  Box: Docker Compose — Caddy + Postgres + Zitadel + MAS + Synapse + coturn
  Outbound SMTP relay (verification/reset mail only — NOT an inbox)
  Future: mail stack on a SEPARATE domain, authenticating against Zitadel
```

### Why this pairing

- **Element X requires MAS.** Element X is a next-gen-auth (MSC3861) native
  client; it does not work with Synapse's legacy built-in OIDC, and Dendrite
  doesn't support next-gen auth at all. That eliminates Dendrite outright and
  disqualifies Synapse's legacy OIDC pattern, even though it looks like fewer
  moving parts. The supported topology is IdP → MAS (upstream OIDC) → Synapse,
  with Matrix user records living in MAS.
- **Zitadel** is the only candidate designed as a *consumer* identity product
  (CIAM): self-registration, email-OTP verification, password reset, passkeys
  and MFA are first-class features, not DIY flows. Lightest real IdP
  (~150–300 MB, Go single binary, PostgreSQL only), AGPL-3.0 (fits the GPL-3.0
  stance), everything free self-hosted. Runner-up: Authentik (heavier,
  ~1 GB idle, workforce-SSO design center) — the fallback if Zitadel↔MAS
  interop snags; the swap is a config change, since MAS is the seam.
  Keycloak is the safe heavyweight fallback. Ory is a box of parts (you build
  the login UI forever). Authelia has no user store. A custom minimal OIDC
  service is the smallest runtime and the largest liability — never from zero.
- **Synapse** is the reference homeserver (80% federation share), first with
  every new Matrix feature, the only one with a scaling story (workers).
  Dendrite is maintenance mode (security fixes only since 2023). Conduit and
  forks are light and Rust, but the Element X path is thinner, there is fork
  churn with incompatible DB formats between forks, a single-instance ceiling,
  and no migration path in either direction.
- **MatrixRTC / Element Call** barely discriminates: media flows through a
  LiveKit SFU + `lk-jwt-service` alongside any candidate; Synapse is where
  it's tested. Gotcha: keep both the well-known `rtc_foci` property and the
  homeserver RTC transports API advertised, or older embedded Element Call
  fails with `MISSING_MATRIX_RTC_TRANSPORT`.

## Deployment target — DECIDED (Kevon, 2026-11-29 ~19:01 EST)

**The current KVM bare-metal box (45.77.162.169) hosts the stack for now.**
No new provider, no new monthly spend. His reasoning: the stack rebuilds from
this repo on any OS anytime, so no new provider is needed yet.

- Shape: one box, Docker Compose (Caddy + Postgres + Zitadel + MAS + Synapse
  + coturn), behind Cloudflare's free proxy (Full strict), Hetzner backups
  equivalent = nightly Postgres dumps to R2 + box snapshots where available.
- Sizing floor for the whole stack on one box: 4 vCPU / 8 GB RAM / 80 GB NVMe.
  Synapse wants 4 GB+ once federation is active; the IdP is small next to it.
  Media/disk, not user count, forces the first step-up. The KVM box (8 cores /
  31 GB / 210 GB) clears the floor with room to spare.
- **Shared-box caveat:** the box also runs the 6 CI runners + Headscale. The
  ID stack shares CPU/RAM/disk with them — a federation spike and a CI queue
  can contend. If contention bites, or when the box goes (destroy was chosen
  2026-11-09, on hold since), the stack moves with this repo to the first
  move-to option below. Nothing about the stack is tied to this host.
- Prerequisites to confirm at provisioning (build order #3): Docker +
  Compose plugin on the box, unattended security updates, firewall posture
  (443 via proxy/Tunnel, UDP 3478/5349 for coturn, never 8448).

**Move-to options (documented, not the plan):** Hetzner Cloud CX32
(4 vCPU / 8 GB / 80 GB NVMe, Ashburn) ~$8–10/mo all-in was the research
recommendation before this decision; Vultr ~$20/mo ("account already exists");
Fly.io ~$25–35/mo. Cloudflare Tunnel is ingress, not hosting — a $0 addition
to hide the origin IP, not a replacement for a box.

> Note: the research files in `research/` still carry the Hetzner
> recommendation as written on 2026-11-29 — they are dated research records,
> preserved verbatim. This section is the current decision and supersedes
> them on hosting.

### Cloudflare free-tier limits that shape the design

- Proxy only speaks HTTP/HTTPS on a fixed port list; **8448 is NOT proxied**.
  Federation must run on 443 via `.well-known` delegation — never open 8448.
- **100 MB max upload** through proxy/Tunnel — fine at launch (Synapse
  default max is 50 MB).
- WebSocket/long-poll sync works fine. **TURN is UDP and can't be proxied or
  Tunnelled** — needs a DNS-only record + open UDP on the box.
- **No SMTP** — IdP verify/reset mail needs a transactional-mail API
  (Resend/Mailgun/SES free tier), a small decision before signup opens.

## DNS plan (proposed, not applied)

See [dns-plan.md](dns-plan.md) and `../dns/records.yaml`. In brief:

- Server name = apex, so users are `@user:sevynid.com` — effectively permanent
  once users exist. `matrix.sevynid.com` hosts Synapse; `auth.sevynid.com`
  hosts the IdP (hostname swap, 2026-12-02); `mas.sevynid.com` hosts MAS;
  `id.sevynid.com` redirects to the sign-in page on `auth.`; all proxied. Apex serves the web presence +
  `.well-known/matrix/server` → `matrix.sevynid.com:443` and
  `.well-known/matrix/client`.
- `turn.sevynid.com` DNS-only (UDP). `_matrix._tcp` SRV as federation
  fallback. CAA record (Let's Encrypt only).
- Anti-spoofing until mail lands: **null MX (`0 .`, RFC 7505) + SPF
  `v=spf1 -all` + DMARC `p=reject`** on the apex — no mail accepted, nothing
  can spoof @sevynid.com. Future mail stays on a separate mail domain.

## Account model

- The IdP (Zitadel) is the single source of truth for accounts — not
  MAS/Synapse. Services never see passwords.
- The canonical identifier is the Zitadel username, set to the handle
  (`kevon@sevynid.com`). A handle, once assigned, can never change.
- Own-email accounts: every account gets a `@sevynid.com` handle as the
  canonical username, with the user's own email as alternate login/recovery.
- Each SevynOS service registers as an OIDC client of Zitadel. The OS setup
  flow sends the user to Zitadel's hosted login/registration (branded
  SevynOS); Zitadel verifies the email with a one-time code, issues the
  account, returns standard OIDC tokens.
- Matrix user records live in MAS (delegated auth, MSC3861).

## Mail flip-a-switch design

Two rules keep the later addition to a switch-flip, not a rebuild:

1. The IdP remains the single source of truth for accounts.
2. The handle stays exactly the Zitadel username.

Then adding mail later is: DNS (MX on a *separate* mail domain) + a mail
server (candidate: Stalwart — Rust, OIDC-native) mapping handle → mailbox 1:1.
Password hashes are portable (Zitadel: bcrypt). Outbound-only transactional
SMTP is still needed on day one for verification/reset mail — that's sending,
not an inbox. Null MX on `sevynid.com` now so handles are never mistaken for
deliverable mail.

## Build order (small shippable pieces)

1. Repo scaffold — docs (this file), Docker Compose skeleton, DNS plan as code
   (no live changes until the hosting decision lands — hosting is now decided:
   the KVM box).
2. Local stack — Compose up on a dev machine; Zitadel + MAS + Synapse talking
   to each other; no public exposure.
3. Provision the KVM box (Docker + Compose, harden, backups).
4. DNS — apply the record set (needs the server-name decision).
5. IdP config + SevynOS branding; transactional-mail sender wired.
6. MAS + Synapse; Element X federation proof (phone ↔ server).
7. Signup-flow test end to end (setup-flow shape, verification, recovery).
8. Hardening + backup-restore drill before any real user is invited.
9. Nothing goes live for real users until Kevon says so.

## Deployment notes (2026-11-30 — pinned stack)

- **Ingress is a Cloudflare Tunnel, not direct 80/443.** The KVM box's ports
  80/443 are owned by Headscale, so Caddy cannot bind them. cloudflared runs
  in the stack and forwards to Caddy on :8080 inside the Docker network; TLS
  terminates at the Cloudflare edge. DNS points at the tunnel (CNAME to
  `<tunnel-id>.cfargotunnel.com`), not at the box IP — see `dns/records.yaml`.
  Only coturn publishes host ports (TURN is UDP and cannot go through the
  Tunnel or the proxy).
- **Pinned versions** (manifests verified 2026-11-30): Zitadel v4.20.6
  (+ zitadel-login v4.20.6), MAS 1.30.0 (no `v` prefix — `v1.30.0` does not
  exist as an image tag), Synapse v1.166.0, Postgres 17.10-alpine, Caddy
  2.10.0-alpine, coturn 4.7.0, cloudflared 2025.11.1. Bump deliberately, one
  at a time, with a backup in hand.
- **Synapse uses the stable MAS block**, not the experimental `msc3861`
  section (deprecated in Synapse 1.136+): `matrix_authentication_service`
  with `endpoint: http://mas:8080` and `secret` matching MAS `matrix.secret`.
- **Secrets never live in git.** `.env` + rendered configs + `secrets/` are
  git-ignored; `scripts/render-configs.py` generates them on the box.
  Zitadel's masterkey (exactly 32 chars) can never change after first boot.
- **Boot is two-phase** (see `docs/runbook.md`): Zitadel first, then MAS +
  Synapse once the MAS OIDC client exists in Zitadel. No SMTP sender yet —
  the first accounts are created by the admin with verified emails.

## Open decisions (in order — one at a time, coordinator does NOT decide)

1. ~~Hosting shape~~ — DECIDED 2026-11-29: KVM box (45.77.162.169) for now;
   Hetzner CX32 first move-to option.
2. **IdP + homeserver pairing** — Zitadel + MAS + Synapse (recommended),
   Authentik fallback, Keycloak safe fallback.
3. **Server name = apex** (`@user:sevynid.com`, effectively permanent) vs
   `@user:matrix.sevynid.com`.
4. **Transactional-mail sender** (Resend/Mailgun/SES free tier) — needed
   before signup opens, not before build.
5. **Signup-flow rules** — handle charset/lowercase, reject `+tags`,
   launch registration policy (email-verified-only + CAPTCHA recommended),
   own-email handling. Dev scope (Kevon, 2026-11-29): just his account + one
   test account while developing — registration stays closed until he opens it.
6. **Future mail domain** — name + buy later, not now.
