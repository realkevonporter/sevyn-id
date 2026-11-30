# SevynOS ID — Identity Provider + Matrix Homeserver Research

**Date:** 2026-11-29 · **Status:** Research only — no building, no DNS changes, no purchases, no repo writes.
**Question:** which self-hosted identity provider + Matrix homeserver pair implements the SevynOS ID?

## Locked requirements (designed to, not re-decided)

- Apple-ID model: one account created at setup — a SevynOS email (`@sevynid.com`) or the user's own email — signs into every SevynOS service.
- The Matrix homeserver is ONE service behind the ID, not the account itself.
- Email handles ONLY for now: `@sevynid.com` is the ID, no inbox. Real mail is PLANNED later and must be a flip-a-switch addition — the mail stack plugs in behind the existing handles with NO rework to the account model, on a separate mail domain so abuse can't poison the ID domain.
- Mobile bridge is Matrix federation: Element X on iOS/Android talks to SevynOS users day one. No branded companion app now.
- Openness wins every conflict; Rust is the default SevynOS language; no Apple-style review gate. One-man operation (Kevon + AI agents) — the stack must be operable by one person, low maintenance, self-hosted, cheap.
- Domain `sevynid.com` is owned (Cloudflare Registrar, bought 2026-11-29). Code home is `realkevonporter/sevyn-id` (public, GPL-3.0).

## TL;DR — recommendation

**Recommended pairing: Zitadel (IdP) + Synapse with MAS (Matrix Authentication Service).**

- **Zitadel** is the only candidate designed from the ground up as a *consumer* identity product (CIAM): self-registration, email-OTP verification, password reset, passkeys and MFA are first-class product features, not flows you assemble. It is also the lightest real IdP (~150–300 MB, Go single binary, PostgreSQL as its only dependency), which leaves the most headroom on a cheap VPS for Synapse + LiveKit.
- **Synapse + MAS** is the only homeserver combination that satisfies the Element X day-one requirement. Element X requires next-generation Matrix auth (MSC3861, implemented by MAS); it does not work with Synapse's legacy built-in OIDC, and Dendrite does not support next-gen auth at all. Synapse is the reference implementation (80% of federated servers), first with every new Matrix feature, and the only homeserver with horizontal scaling for later.
- **Runner-up: Authentik + Synapse/MAS.** Loses on resource use (~1 GB idle, 4 containers incl. Redis) and on design center — it is a workforce-SSO product where consumer signup is a flow you build, whereas Zitadel's is a feature you turn on. It wins on community size and has a proven real-world MAS pairing, so it is the fallback if Zitadel↔MAS interop hits a snag in testing (the swap cost is low — MAS is the seam, see §3).

```
                         ┌─────────────────────┐
  SevynOS setup ───────► │  Zitadel (IdP)      │  owns users, passwords,
  "Sign in with         │  id.sevynid.com     │  handles, email verification
   SevynOS ID" (OIDC)   └──────┬──────────────┘
                               │ upstream OIDC
                         ┌──────▼──────────────┐
                         │  MAS                │  Matrix auth: sessions,
                         │  auth.sevynid.com   │  registration policy, tokens
                         └──────┬──────────────┘
                               │ delegated auth
              ┌────────────────▼───────────────┐
              │  Synapse (+ PostgreSQL)        │  Matrix IDs @user:sevynid.com
              │  matrix.sevynid.com            │  federation, rooms, E2EE
              └──────┬───────────────┬─────────┘
                     │               │ MatrixRTC
              Element X (iOS/Android)   LiveKit SFU + lk-jwt-service
              via federation            (Element Call voice/video)

  Outbound SMTP relay (verification/reset mail only — NOT an inbox)
  Future: mail stack on a SEPARATE domain, authenticating against Zitadel (§4)
```

**Rough cost at small scale (tens to low-hundreds of users): ~$5–10/month all-in.** See §6.

---

## 1. Self-hosted OIDC identity providers

All six speak OIDC. The differences that matter here are: (a) is consumer self-registration a product feature or a DIY project, (b) how many moving parts one operator maintains, (c) resource footprint next to Synapse, (d) license.

### Comparison table

|  | Keycloak | Authentik | Zitadel | Ory (Hydra + Kratos) | Authelia | Minimal custom OIDC |
|---|---|---|---|---|---|---|
| What it is | Full IAM platform, one Java service | Full IdP, visual flow engine | Full CIAM platform, API-first | Headless Go building blocks | Forward-auth proxy, OIDC beta | Bespoke service on an OIDC library (e.g. Go `ory/fosite`, Rust `openidconnect` crate) |
| Language/runtime | Java (Quarkus/JVM) | Python/Django + Go proxy | Go (single binary) + separate Next.js login UI container | Go (static binaries) | Go (single binary) | Go or Rust |
| Containers / deps | 2 (app + PostgreSQL) | 4 (server, worker, PostgreSQL, Redis) | 3 (app, login UI, PostgreSQL) | 2+ services + DB each, + self-built login UI | 1–2 (+ LDAP/LLDAP for users) | 1 + DB |
| Idle RAM, whole stack | ~480–540 MB (vendor sizing: 1,250 MB with 10k cached sessions) | ~715 MB–1 GB | ~300–450 MB (app itself ~150–300 MB) | ~100–200 MB per service | ~50–70 MB | ~50–100 MB |
| RAM floor that still serves logins | 1 GB VM | ~1.25 GB VM | ~768 MB VM | ~512 MB–1 GB | ~768 MB VM | tiny |
| CPU per password login | ~72 ms (Argon2id) | ~1,190 ms (PBKDF2-SHA256, 1M iters) — 1.8 logins/s on 2 vCPU | ~1,000 ms (bcrypt cost 14) — ~2 logins/s on 2 vCPU | low (Go, configurable hasher) | ~195 ms | yours to choose |
| Signup + email verification | Yes, per-realm self-registration + verify-email flow, built in | Yes — enrollment flow you compose in the visual flow editor + email stage | Yes — first-class self-registration: profile + password + ToS, email one-time-code verification, re-request code | You build it: Kratos has the APIs (registration, verification, recovery), the screens are yours | **No** — no user store, nowhere to put a new user | You build all of it |
| Password reset | Built in, email link/code | Recovery flow you compose | Built in (code by email/SMS, or API returns the code for your own sender) | Kratos recovery API; screens yours | Self-service reset only for existing directory users | You build it |
| "Sign in with SevynOS ID" (OIDC) | Yes, certified OIDC provider; also SAML, LDAP, Kerberos | Yes, OIDC + SAML + LDAP + RADIUS + SCIM | Yes, OIDC + SAML + LDAP; passkeys/WebAuthn native | Hydra is a certified OIDC provider; SAML via separate Polis service | OIDC provider is open beta, no stability guarantee | Yes, if you implement it correctly |
| MFA / passkeys | TOTP/HOTP, WebAuthn incl. passwordless, recovery codes | TOTP, WebAuthn, SMS, Duo, static codes | TOTP, email/SMS OTP, U2F, WebAuthn/passkeys; MFA can be forced | Via Kratos authenticators | TOTP, WebAuthn, Duo push | You build it |
| Admin experience | Full web console + REST API + `kcadm.sh`; dated UI, deep config trees | Modern polished console, visual flow designer, blueprints-as-code | Management Console + APIs for everything; event-sourced audit trail | CLI + APIs in open source; the web console is Enterprise/paid | No admin UI at all — YAML on disk | Yours |
| Maintenance for one operator | One service + DB to upgrade; monthly patches; frequent CVEs (six fixed in two releases, incl. two unauthenticated DoS, week 38 2026); major versions can break config | Server + worker + Redis + DB; calendar-versioned releases; upgrades generally smooth; some features behind paid Enterprise licence | One binary + DB; simplest upgrade story of the three full IdPs; smaller community = fewer forum answers when stuck | N services × N DBs × N configs, plus a login/consent app you own forever; every CVE is yours to track per service | Trivial to run, but it is not an account system — it needs a directory beside it | Smallest runtime, largest *responsibility*: you are the vendor for password hashing, brute-force defence, session handling, token storage, and every auth CVE |
| License | Apache 2.0 | MIT core; Enterprise features under separate licence | **AGPL-3.0 since v3 (Mar 2025)**; was Apache 2.0 | Apache 2.0 (Kratos, Hydra) | Apache 2.0 | Yours (GPL-3.0 if in sevyn-id) |
| Verdict | Safest, most documented, everything free | Best operator UX for workforce SSO; heaviest stack | **Best fit for a consumer ID product** | Most flexible, most work — wrong for v1 | Disqualified as the account store | Don't build v1; revisit only if the ID becomes a product surface needing deep OS integration |

Sources: measured idle-RAM/CPU figures from ComputingForGeeks (Keycloak 26.8.0, Authentik 2026.8.3, Zitadel v4.19.4, Authelia 4.39.28, Oct 2026, same 2-vCPU VM) and Melonslab's same-server Keycloak-vs-Authentik test; Zitadel self-service docs (zitadel.com); Ory/Keycloak comparison (skycloak.io, devops-daily.com, Nov 2026); Authelia/Authentik/Keycloak comparison (stackharbor.com).

### Per-option notes

**Keycloak (26.x, Java).** The incumbent: in production since 2014, Red Hat lineage, now CNCF incubating. The most complete free feature set — registration, email verification, brute-force lockout, password history, WebAuthn, SAML/LDAP brokering, and (since 26.8) a SCIM API — with nothing held back behind a paywall. Fastest logins by far (26/s vs ~2/s for Authentik/Zitadel on the same 2-vCPU VM — irrelevant at our scale, but it shows the engineering margin). Why it isn't the pick: it is an *enterprise workforce* IAM tool. The consumer signup journey exists but is enterprise-flavored and theming the login pages to feel like an Apple-ID-grade product is real work; the admin console is powerful but famously nested; and the JVM wants ~0.5–1 GB that Synapse also wants. It is the lowest-risk fallback if Zitadel falters — boring, documented, everything free.

**Authentik (2026.8, Python/Django).** The self-hosting community favorite. Its distinguishing feature is the visual flow engine: login, enrollment, recovery and MFA are drag-and-drop pipelines, which is exactly the control a consumer signup journey needs *without writing code* — and it is the only candidate that can also put a login gate in front of apps that have no sign-in of their own (forward auth), plus built-in LDAP/RADIUS outposts for future services. Real-world precedent for our exact topology exists: a published deployment runs **Authentik → MAS → Synapse** (auth.maio-tech.com → MAS → Synapse, local passwords disabled, users exclusively via Authentik). Why it isn't the pick: heaviest stack (server + worker + PostgreSQL + Redis, ~1 GB idle), slowest logins (PBKDF2 1M iterations ≈ 1.2 s CPU per login — fine at tens of users, but it is the most CPU-hungry), and its design center is workforce SSO, so consumer self-registration is a flow you assemble rather than a feature you enable. Strongest runner-up.

**Zitadel (v4.x, Go).** Built as CIAM — i.e. built for exactly this: a product's end users signing themselves up. Self-registration with mandatory profile fields, password, ToS acceptance and email one-time-code verification is a toggle, not a project; password reset, passkeys, TOTP/email/SMS second factors, social/external IdPs and per-organization branding are all in the free self-hosted edition. Single Go binary + PostgreSQL only (no Redis, no worker, no cache layer — stateless, everything in Postgres), ~150–300 MB, seconds to start. Multi-tenancy is a first-class primitive (Organizations), which maps cleanly onto a future where SevynOS ID serves more than one product. Caveats: smallest community of the three full IdPs (fewer forum answers); the login UI ships as a separate container in the compose stack; and the license changed from Apache 2.0 to **AGPL-3.0 in v3 (March 2025)** — unproblematic for SevynOS (GPL-3.0 project; AGPL is copyleft-compatible in spirit, and as a separately-deployed service it imposes no obligations unless modified and network-exposed, in which case sharing changes back is the point anyway). Also note Zitadel's own sizing guidance gets Postgres-hungry at high request rates (roughly 1 CPU core per 100 req/s) — irrelevant at tens-to-hundreds of users.

**Ory (Hydra + Kratos, Go).** Genuinely excellent engineering — Hydra is a certified OIDC provider, Kratos handles identities/credentials/sessions, Keto does Zanzibar-style permissions — but it is a box of parts, not a product. Kratos is API-only: *no login UI ships*; you build and forever maintain the registration, verification, recovery and login screens (Ory Elements React components are only a starting point), and the admin console is Enterprise/paid. Each service has its own DB and config to upgrade. Right when the sign-in experience is the product and you have engineers to own it; wrong for a one-person v1.

**Authelia (4.39, Go).** Lovely, tiny (~50 MB), and the wrong tool: it does not own a user directory (YAML file or an LDAP server beside it) and has no self-registration — there is nowhere to put a new user. Its OIDC provider is still open beta with no stability guarantee. Disqualified as the account system. Keep in mind for later as a forward-auth proxy in front of admin panels.

**Minimal custom OIDC service.** The smallest footprint and the fullest control — including writing it in Rust, which would match the SevynOS language default. The cost is that you become the vendor for the most security-sensitive code in the whole system: password hashing (Argon2id), email-verification and reset token handling, brute-force/lockout defence, session and refresh-token storage, breach detection, and every future auth CVE. For an identity system, "we wrote it ourselves" is a liability, not a feature, at v1. If deep OS integration ever demands a custom IdP, the right move is to fork/extend Zitadel or Keycloak, not start from zero.

### How "sign in with SevynOS ID" works in the recommended stack

Zitadel is the OIDC provider. Each SevynOS service (Matrix via MAS, future services, the OS setup flow itself) registers as an OIDC client. The OS setup flow sends the user to Zitadel's hosted login/registration (branded SevynOS), Zitadel verifies the email with a one-time code, issues the account, and returns standard OIDC tokens. Services never see passwords. The user's canonical identifier is their Zitadel username, set to the handle (`kevon@sevynid.com`) — see the username-mapping gotcha in §3.

---

## 2. Matrix homeservers

### Comparison table

|  | Synapse | Dendrite | Conduit (and forks Tuwunel / Continuwuity) |
|---|---|---|---|
| What it is | The reference implementation, from Element; every Matrix feature lands here first | Second-generation rewrite by the Matrix team | Lightweight Rust servers; Conduit is the original, Tuwunel/Continuwuity are its active successors |
| Language | Python (+ Rust parts) | Go | Rust |
| Status (Oct 2026) | Active, v1.163.0, releases ~every 2 weeks; 817 commits in 12 months | **Maintenance mode — security fixes only** since 2023; last image Aug 2025; 2.2% federation share | Conduit active but beta, v0.10.15; conduwuit archived May 2025; Tuwunel v1.9.4 (official successor, matrix-construct, Swiss-gov-backed) and Continuwuity v26.9.1 (community fork) both active |
| Database | PostgreSQL (SQLite testing-only) | PostgreSQL or SQLite | Embedded RocksDB (or SQLite); no external DB |
| Idle RAM | 300–500 MB fresh; 1 GB+ once users join large federated rooms; 2–4 GB with active federation | 50–100 MB idle; 150–400 MB active | 20–50 MB idle; 200–500 MB under load (1,000+ users) |
| Federation share | ~80.6% of federated servers | 2.2% | Conduit 3.5%, Continuwuity 6.5% (Mar 2026) |
| Simplified Sliding Sync (Element X requires it) | Yes, native since 1.114 | **No** | Yes (Conduit + both forks) |
| Next-gen auth / MAS (Element X requires it) | Yes — MAS is built for Synapse; matrix.org migrated Apr 2025 | **No — not supported, no plan** | Partial: Conduit added OIDC login options; Tuwunel supports next-gen auth natively and can also sit behind MAS as an upstream login provider (newer, less-trodden path) |
| MatrixRTC / Element Call (voice+video) | Yes — `matrix_rtc` support + RTC transports API; LiveKit SFU + `lk-jwt-service` alongside | No (no active feature work) | Tuwunel/Continuwuity serve the RTC transports API; Element Call works with the same LiveKit sidecars |
| Bridges, bots, admin tooling | Everything is tested against Synapse first | Most bridges work; some Synapse-only admin APIs missing | Basic appservice support; some bridges/admin tools assume Synapse |
| Horizontal scaling | Yes — workers, then multi-instance | Monolith → polylith | No — single instance only |
| License | AGPL-3.0 (or commercial) | AGPL-3.0 | Apache 2.0 (all three) |
| Maintenance for one operator | Heaviest: Postgres to tend, media store grows (5–10 GB/yr of chat for a small server), workers to tune later; but the most documentation, the most forum answers, and `matrix-docker-ansible-deploy` / ESS Community package the whole stack (Synapse + MAS + Element Call + LiveKit) | Light to run, dead-end to build on: no new features, no Element X, no MAS | Lightest to run (single binary, embedded DB, no Postgres); but fork-governance risk (the conduwuit→Tuwunel/Continuwuity split was a governance fork; DB formats are incompatible *between forks* — choose once, no migration path), and thinner docs |
| Verdict | **The pick.** Only one that meets the Element X requirement with full features | Disqualified by the Element X requirement | Credible lightweight alternative, but the wrong bet for the flagship ID: no MAS-native path as mature as Synapse's, single-instance ceiling, fork risk, and **no migration path from Synapse later — or to Synapse from here** |

Sources: Matrix Docs server comparison + overview (checked 2026-10-18); areweoidcyet.com (next-gen auth tracker, updated 2026-01-30); federation shares from MatrixRooms.info via TWIM 2026-03-06; Tuwunel MAS docs.

### Per-server notes

**Synapse.** The boring, correct choice. It is where Element tests everything (Element X, MAS, Element Call, bridges), it has 80% of the federation, and it is the only server with a scaling story (workers) if SevynOS ID ever grows past one box. Its costs are real — Python memory appetite (budget 1 GB+, more once users join big federated rooms), PostgreSQL as a hard requirement, a media store that grows with use — but at tens to low-hundreds of users on a 4–8 GB VPS it is comfortable, and the operational burden is mostly *known*: the deployment playbooks (`matrix-docker-ansible-deploy`, Element's ESS Community chart) already encode the Synapse + MAS + LiveKit + Element Call topology, which is worth a great deal to a one-person operator.

**Dendrite.** Ruled out on a single fact: it is in maintenance mode (security fixes only, since 2023), does not support next-gen auth/MAS, and therefore cannot serve Element X. It is fine for existing deployments; it is not a starting point for a new one in 2026.

**Conduit / Tuwunel / Continuwuity.** The Rust family is genuinely attractive — 20–50 MB idle, single binary, embedded DB, no Postgres — and it aligns with the Rust-default lock. Two problems decide against it for v1. First, the Element X path is thinner: Tuwunel does support next-gen auth and can integrate with MAS, but that integration is newer and far less exercised than Synapse+MAS (matrix.org, the reference deployment, is Synapse+MAS). Second, the family has governance churn: Conduit → conduwuit → a split into Tuwunel (official successor) and Continuwuity (community fork), with **incompatible database formats between forks** — pick wrong and the only migration is a wipe. The right time to revisit the Rust servers is if Synapse's footprint ever forces a second, smaller box — not as the home of the flagship identity.

**What about voice/video calls?** MatrixRTC/Element Call is largely homeserver-independent: the media flows through a **LiveKit SFU** (Go, light) plus an `lk-jwt-service` that mints SFU tokens, and the homeserver only advertises the transport (Synapse's `matrix_rtc` / MSC4143 transports API; Tuwunel and Continuwuity serve the same API). So calls do not discriminate between the candidates much — but Synapse is where Element Call is tested, and the Ansible playbook wires all three pieces together. Note the 2026-11-07 comms decision already locked MatrixRTC+LiveKit for the FaceTime equivalent, and the M10 check proved it in QEMU — the homeserver choice here is about *which server the proven call stack hangs off*, and that is Synapse. One gotcha from the playbook's recent history: Element Web/Desktop's embedded Element Call (v0.22) discovers transports via the client well-known file, while newer Element Call (v0.24+) uses the homeserver RTC transports API — keep both advertised until the clients catch up, or calls fail with `MISSING_MATRIX_RTC_TRANSPORT`.

---

## 3. How the two connect: one account signs into Matrix

There are three patterns. Only the first is the current, supported one for a new deployment.

### Pattern A — Next-gen auth: IdP → MAS → Synapse (RECOMMENDED)

- **MAS (Matrix Authentication Service)** sits between the IdP and Synapse. It is a Rust single binary with its own PostgreSQL database, maintained by Element (Apache 2.0; v1.0 released Feb 2025). matrix.org migrated to it in April 2025.
- MAS is configured with the IdP as an **upstream OIDC provider** (`upstream_oauth2`): any OIDC-compliant provider works with the authorization-code flow (Zitadel, Authentik and Keycloak all qualify; MAS does *not* support SAML — a Dex bridge would be needed, which we don't). MAS can also keep a local password database alongside upstream login.
- Login flow: Element X (or any next-gen client) talks OIDC to **MAS directly**; MAS redirects to Zitadel for authentication; on return MAS creates/links the Matrix user and issues Matrix tokens. Synapse delegates *all* authentication to MAS and no longer owns user passwords or sessions — **the Matrix user records live in MAS**, not in Synapse.
- Registration policy lives in MAS (`policy.registration`, `require_email`): open, closed, or invite-only. This is where abuse control for a federated homeserver sits.
- MAS also provides the account-management UI (sessions, password change, email change) that users see.
- Deployment note: with Synapse 1.136+ the MAS integration is stable; MAS needs its own database and a secret token for Synapse admin APIs. The `matrix-docker-ansible-deploy` playbook automates this whole topology.

### Pattern B — Legacy: Synapse built-in OIDC + mapping provider (DO NOT BUILD ON)

- Synapse's `oidc_providers` config talks OIDC directly to the IdP. On first login a **mapping provider** (a Python module you supply, e.g. `synapse.handlers.oidc`'s default or a custom one) maps IdP claims to a Matrix user: it returns a `localpart` (or `None`, in which case Synapse serves a page letting the user pick their own username) and a display name. The mapping is stored permanently on first login — the localpart can never change afterwards.
- This works with Element Classic/Web/Desktop and older clients. **It does not work with Element X, now or ever** — Element X is a next-gen-auth-native client and there is no plan to make it work with non-MAS setups. Since the locked requirement is Element X day one, Pattern B is disqualified for this build. It is also the direction the ecosystem is leaving: matrix.org's migration, and Synapse's own docs, treat built-in OIDC as legacy auth.
- Kept here only so nobody "simplifies" to it later: it looks like fewer moving parts (no MAS), but it forfeits the flagship mobile client.

### Pattern C — Shared-secret registration (bots/bridges only, not users)

- The IdP (or an admin script) creates Matrix users by calling Synapse's admin API with a shared secret. Passwords then live in two places, there is no SSO session, password changes don't propagate, and deprovisioning is manual. Useful for provisioning bridge/bot accounts; wrong for human users.

### Gotchas

1. **Element X requires MAS — this is the single most consequential fact in this report.** Any pairing that cannot do IdP → MAS → Synapse (or a homeserver with native next-gen auth) fails the mobile-bridge requirement. That eliminates Dendrite outright and makes Synapse+MAS the default.
2. **Username mapping from email handles.** Matrix localparts allow only lowercase `a-z 0-9 . _ = - / +` (and are case-sensitive in theory, lowercase in practice). Email localparts can contain uppercase and other characters, and `+tags` (`kevon+test@sevynid.com`) must be rejected or normalized, or two handles collide. With MAS, the localpart is imported from the upstream IdP's claims via MAS's user-attribute mapping — configure Zitadel to emit the canonical handle as the username claim and MAS to use it verbatim. Decide the normalization rule once (lowercase; reject `+` and anything outside the Matrix charset at signup) — a localpart, once assigned, can never change.
3. **The server name is forever.** Matrix IDs are `@localpart:server_name`, and the server name can never change for a homeserver. The natural choice is `sevynid.com` itself (not `matrix.sevynid.com`): then the Matrix ID **is** the SevynOS ID — `@kevon:sevynid.com` — and federation delegation (`/.well-known/matrix/server` on `sevynid.com`) points at the actual host. This is a day-one decision; flag it to the coordinator, but there is no serious alternative.
4. **Own-email accounts need a handle too.** The locked model lets a user sign up with their own email instead of a `@sevynid.com` address. That user still needs a Matrix localpart. The consistent model (recommended, needs coordinator confirmation): **every account gets a `@sevynid.com` handle as its canonical username**; an own-email address is an alternate login/recovery contact on the same account, not a second identity. The alternative — localpart from a separately chosen username — creates two namespaces to keep in sync and is worse.
5. **MAS is a second user store — keep it a cache, not the source of truth.** With Pattern A, Matrix user records live in MAS's database. The IdP (Zitadel) must remain the authoritative account store: account creation, handle changes, deactivation and deletion happen in Zitadel and propagate (MAS links upstream identities by stable upstream user ID, not by email — so email changes don't orphan the link, but *deletion* in Zitadel does not automatically delete the MAS user; the build needs a deprovisioning path, e.g. MAS admin API on account delete).
6. **Registration abuse.** An open federated homeserver with self-registration is a spam/abuse magnet. Start with email-verification-required registration (Zitadel enforces this at the IdP; MAS `require_email` enforces it at the Matrix layer too), rate limits, and consider a CAPTCHA (hCaptcha/Turnstile) at the IdP before opening registration widely. This is a product decision for the coordinator, not a default to drift into.
7. **No migration between homeservers.** There is no supported migration Synapse ↔ Dendrite ↔ Conduit family (and not even between Tuwunel and Continuwuity — incompatible RocksDB formats). The homeserver choice is effectively permanent. That permanence argues for Synapse, the reference implementation, over the lighter but chancier options.

---

## 4. The flip-a-switch mail constraint

Locked: handles only now; a real mail service later must plug in behind the existing handles with **no rework to the account model**, on a **separate mail domain**. What the IdP/homeserver choice must preserve:

| Requirement | How it is preserved |
|---|---|
| **The IdP owns the user store, not the homeserver** | Accounts, handles, password hashes and verification state live in Zitadel's PostgreSQL. MAS/Synapse hold derived/linked records only. When mail arrives, the mail server authenticates against Zitadel — it never needs to read Synapse or MAS. If the homeserver had owned accounts, mail would have to be bolted onto Matrix. |
| **The handle is already a routable-style identifier** | `kevon@sevynid.com` is email-shaped by construction. Adding mail later is DNS (MX) + a mail server that maps handle → mailbox 1:1. No identifier migration, no renames, no user action. This is why the handle must stay exactly the Zitadel username (see §3.2). |
| **Password hashes must be portable and standard** | Zitadel stores bcrypt (cost 14) — a standard, portable hash. A future mail server (e.g. Stalwart, which is Rust and speaks OIDC/OAuth2 natively, or Postfix/Dovecot with an IdP-backed auth lookup) can verify the same credentials. Avoid any IdP that hides hashes, uses a proprietary scheme, or cannot export users. (Keycloak: Argon2id, exportable via API/realm export. Authentik: PBKDF2, exportable. All three pass; a custom IdP would need to deliberately preserve this.) |
| **Email verification state lives in the IdP** | "This address is verified" is an IdP fact. The mail service must be able to trust it (and the homeserver must not develop its own competing notion of verified). Zitadel's verification (email OTP at registration) is the single source. |
| **Separate mail domain from day one (in planning, not in DNS)** | Real mail lives on a *different* domain than `sevynid.com` (mail-domain name is open decision #4; `sevynid.com` itself stays ID-only). Abuse/spam reputation from the mail service can then never poison the ID domain. Do not publish MX records for `sevynid.com` now — a null MX (`0 .`) is the correct explicit "this domain takes no mail" signal, and it prevents anyone mistaking handles for deliverable addresses. |
| **Outbound mail is needed on day one anyway** | Verification and password-reset emails need an *outbound-only* SMTP sender from launch (transactional provider — SES/Postmark free tier, or the VPS provider's relay). That is not "the mail service" and must not be confused with it: no inbox, no MX, no storage — just sending. Budget it as a line item, not an architecture. |
| **One writer of the handle** | Only Zitadel creates/renames handles. MAS imports the username claim; the future mail server reads the same username. If any second system ever mints handles, the namespaces diverge and the flip-a-switch promise breaks. |
| **Keep the seam standard (OIDC/OAuth2)** | The mail server should authenticate users via OIDC against Zitadel (Stalwart does this natively) or via a standard SASL lookup — not via a bespoke API. Standards at the seam are what make the later addition a switch-flip instead of a project. |

Net: nothing in the recommended pairing endangers the mail constraint, *provided* the IdP remains the single source of truth for accounts and the handle stays the Zitadel username. The two things that would break it — letting MAS/Synapse own account creation, or letting handles drift from usernames — are process rules for the build, not product choices.

---

## 5. Recommendation, in full

### Recommended: Zitadel + Synapse/MAS (+ LiveKit for calls)

**Why Zitadel wins the IdP slot:**
- Only candidate whose *product* is consumer signup — self-registration, email-OTP verification, password reset, passkeys and MFA are features, not DIY flows. The SevynOS ID is a consumer product; the IdP should be one.
- Lightest real IdP (~150–300 MB, Go single binary, PostgreSQL only) — leaves the most room on one small VPS for Synapse, which is the hungry one.
- Fewest moving parts for one operator: one binary + one database, no Redis, no worker, stateless (scale = start a second instance).
- AGPL-3.0 aligns with SevynOS's GPL-3.0 stance; everything is free self-hosted, nothing held back.
- Clean, standards-compliant OIDC as MAS's upstream provider; Organizations primitive for future multi-product use.

**Why Synapse+MAS wins the homeserver slot:**
- Only combination that satisfies Element X day one (next-gen auth via MAS + native Simplified Sliding Sync).
- Reference implementation, 80% federation share, first with every new feature, only one with a scaling story.
- The deployment is a solved problem: `matrix-docker-ansible-deploy` (and Element's ESS Community chart) package Synapse + MAS + Element Web + Element Call + LiveKit as one topology — the closest thing to a one-operator runbook that exists.
- Rust MAS keeps the auth layer itself in the Rust family, even though Synapse is Python.

**What would flip the pick:** if Zitadel↔MAS interop hits a real snag in integration testing (it shouldn't — both are standard OIDC — but it is the least-exercised link in the recommendation), fall back to **Authentik + Synapse/MAS** with no architecture change: MAS is the seam, and swapping the upstream OIDC provider is a config change, not a rebuild. The other flip signal is community risk: if Zitadel's small community becomes a practical problem (a blocking bug with no forum answer), Keycloak is the boring fallback — same seam, same swap cost.

### Runner-up: Authentik + Synapse/MAS

Loses on: ~1 GB idle stack (4 containers incl. Redis) on a box where Synapse also wants memory; slowest logins of the full IdPs; workforce-SSO design center (consumer signup is a flow you assemble in the visual editor, not a first-class feature); some features behind a paid Enterprise licence (not the ones this build needs, but the line exists). Wins on: largest self-hosting community and best operator UX (visual flows, polished console), a *proven* real-world Authentik→MAS→Synapse deployment to copy, and the widest built-in protocol surface (LDAP/RADIUS/forward-auth) for future services. If the deciding factor were "most forum answers at 2am" instead of "best consumer-signup product per megabyte", Authentik would win.

### Explicitly not recommended for v1

- **Ory:** right architecture, wrong operator count. N services + a login UI you own forever.
- **Authelia:** not an account system (no user store, no self-registration, OIDC beta).
- **Custom minimal OIDC:** smallest runtime, largest liability. Revisit only if the ID needs deep OS integration — and then by forking Zitadel/Keycloak, not from zero.
- **Dendrite:** maintenance mode, no MAS, no Element X. Dead end.
- **Conduit/Tuwunel/Continuwuity:** attractive and Rust, but thinner Element X path, fork-governance risk, incompatible DB formats between forks, single-instance ceiling, and no migration path in either direction. Revisit if Synapse's footprint ever forces a second box.

---

## 6. Rough monthly cost at small scale (tens to low-hundreds of users)

All figures are list prices found in research, Nov 2026; verify at purchase time. Assumes one VPS, Docker Compose via `matrix-docker-ansible-deploy` or equivalent, backups to object storage.

| Item | Cost |
|---|---|
| VPS — Hetzner CX22, 2 vCPU / 4 GB RAM / 40 GB NVMe / 20 TB traffic | **€3.79/mo (~$4.50)** |
| VPS headroom — likely step-up once Synapse media + Postgres grow: next size (4 vCPU / 8 GB class) | ~€7–9/mo (estimate — verify at the time; CX22 is the verified floor) |
| Domain `sevynid.com` (already bought, Cloudflare Registrar) | $11.81/yr ≈ **$1/mo** amortized |
| Transactional outbound email (verification/reset only) — SES / Postmark free tier | **$0** at this volume (SES free tier: 3,000 msgs/mo from EC2; Postmark free: 100/mo — use SES-class pricing) |
| Backups — Postgres dumps + media volume to object storage (Hetzner/S3-compatible) | ~$1–3/mo at this scale |
| **Total, small scale** | **~$5–10/mo** (CX22) to **~$10–15/mo** (stepped-up VPS) |

Notes:
- The whole stack (Zitadel + Postgres, MAS + Postgres, Synapse + Postgres, LiveKit, reverse proxy) fits on the 4 GB CX22 at tens of users; Synapse is the component that will force the step-up first, via media storage and federated-room memory, not user count. 40 GB disk is the tighter constraint than RAM — plan the volume/snapshot story before media accumulates.
- No per-user licensing anywhere in the recommended stack: Zitadel AGPL, Synapse AGPL, MAS Apache 2.0, LiveKit Apache 2.0 — cost is flat with users until hardware forces a step-up.
- The dev KVM bare-metal box (45.77.162.169) must NOT host production ID services (temporary, destroy chosen). Tokrah prod (66.135.11.135) is never to be touched. Hosting shape is the subject of the parallel hosting/DNS research — this report only prices the shape, it does not choose a provider.
- At low-hundreds of *active* users with heavy federation, expect the stepped-up VPS plus a larger volume; still a one-box deployment. Horizontal scaling (Synapse workers, separate Postgres) is a later bridge, not a v1 concern.

---

## 7. Open decisions for the coordinator (not mine to decide)

These surfaced during research and need a ruling before/during the build. Listed, not decided:

1. **IdP + homeserver pairing** — this report recommends Zitadel + Synapse/MAS; Authentik + Synapse/MAS is the runner-up. (Coordinator open decision #3.)
2. **Hosting shape + monthly spend** — parallel research track (`research-hosting-dns.md`); this report only prices it.
3. **Matrix server name** — recommended `sevynid.com` (so `@user:sevynid.com` *is* the SevynOS ID), delegated to the real host via well-known. Permanent once chosen.
4. **Own-email accounts** — recommended: every account gets a `@sevynid.com` handle as canonical username; own email is an alternate login/recovery contact. Alternative is a separately chosen username namespace.
5. **Registration policy at launch** — open vs email-verified-only vs invite-only. Recommended starting point: email-verification-required, with CAPTCHA at the IdP, before any open registration.
6. **Future mail domain name** — separate domain, name + buy later, not now. (Coordinator open decision #4.)
7. **Signup flow details** — verification, recovery, handle rules (lowercase, charset, `+tag` rejection). (Coordinator open decision #5.)

---

## Sources

- ComputingForGeeks, "Keycloak vs authentik vs Zitadel vs Authelia 2026" (measured idle RAM/CPU/login throughput, Oct 2026) — https://computingforgeeks.com/keycloak-vs-authentik-vs-zitadel-vs-authelia/
- Melonslab, "Keycloak vs authentik: self-hosted SSO compared" (same-server test, 2 vCPU/8 GB) — https://www.melonslab.com/guides/keycloak-vs-authentik
- SSD Nodes, "Keycloak vs Authentik vs Zitadel on one VPS" (vendor sizing figures) — https://www.ssdnodes.com/learn/keycloak-vs-authentik-vs-zitadel
- Zitadel docs, "Self Service in ZITADEL" — https://zitadel.com/docs/concepts/features/selfservice
- Skycloak, "Keycloak vs Ory (2026)" — https://skycloak.io/blog/keycloak-vs-ory-comparison/
- SSOJet, "Self-Hosted vs Managed Identity: Keycloak, Zitadel, SaaS" — https://ssojet.com/blog/self-hosted-vs-managed-identity
- Matrix Docs, "Server Comparison" (checked 2026-10-18) — https://matrixdocs.github.io/docs/servers/comparison
- Matrix Docs, "Matrix Homeservers Overview" — https://matrixdocs.github.io/docs/servers/overview
- areweoidcyet.com — Matrix next-gen auth (MSC3861) tracker, updated 2026-01-30 — https://areweoidcyet.com/
- Matrix.org, "Matrix.org will migrate to MAS on Apr 7th 2025" — https://www2.matrix.org/blog/2025/04/matrix-auth-service/
- MAS docs, "Configure an upstream SSO provider" — https://matrix-org.github.io/matrix-authentication-service/setup/sso.html
- Synapse docs, "SSO Mapping Providers" — https://matrix-org.github.io/synapse/develop/sso_mapping_providers.html
- Tuwunel docs, "Matrix Authentication Service (MAS)" integration — https://gm.monasef.ir/matrix-construct/tuwunel/src/branch/main/docs/authentication/providers/mas.md
- Cloudron forum, "Has anyone got the Element X App working with Cloudron Matrix?" (Element X requires MAS) — https://forum.cloudron.io/topic/12888/has-anyone-got-the-element-x-app-working-with-cloudron-matrix/19
- Hetzner CX22 pricing, Nov 2026 (~€3.79/mo, 2 vCPU/4 GB/40 GB/20 TB) — https://www.cloudpicked.com/hetzner-cloud-review-en.html and https://bestusavps.com/best-for/4gb-ram/
