# SevynOS ID — Hosting + DNS Research

Date: 2026-11-29. Research only — nothing built, nothing written to DNS, no purchases.
Domain: **sevynid.com** — Cloudflare Registrar, zone `29a7d5d4894d746db6e9223355375874`, status active,
nameservers albert/dawn.ns.cloudflare.com, account `38eeaf1bae65be7c19709b7fc5b3edf5`.
Verified via `cf.py` (read-only) on 2026-11-29: **DNS is empty, 0 records.**

Services to host: an OIDC identity provider, a Matrix homeserver (first service behind the ID),
a small signup/landing web presence. Later: a mail stack on a **separate** mail domain.

Hard constraints from the program: the SevynOS dev KVM bare-metal box (45.77.162.169) is
temporary and must NOT host production ID services. Tokrah prod (66.135.11.135) is never to be
touched. One-man operation (Kevon) + AI agents; cheap and low-maintenance wins. Rust is the
default language; GPL/open ethos.

## 0. What the stack actually needs (sizing floor)

- **Synapse** (reference Matrix homeserver): 2 GB RAM minimum, **4 GB+ recommended**; Postgres
  (not SQLite) for anything real; 20 GB disk minimum, media grows unboundedly over time.
  RAM appetite is driven less by user count than by federation: joining one giant public room
  can spike memory to several GB. Keep federation, cap the cache factor, don't join huge rooms.
- **IdP**: depends on choice — Keycloak ~0.5–1 GB+ idle (Java), authentik ~150–400 MB
  (Python/Go), Ory Hydra+Kratos ~50–110 MB (Go, headless, no login UI), Rauthy (Rust) tiny.
- **Postgres**: one shared instance can serve IdP + Synapse (~200–400 MB at this scale).
- **Reverse proxy + TURN**: Caddy/Traefik (~50 MB) + coturn for Matrix voice/video calls
  (UDP — see §2, this cannot go through Cloudflare's proxy).
- **Practical floor for all of it on one box: 4 vCPU / 8 GB RAM / 80 GB NVMe.**
  4 GB RAM works at launch with tight tuning, but leaves no headroom for a federation spike
  plus IdP plus Postgres; 8 GB is the sane starting point.

## 1. Hosting options compared

### (a) Small dedicated VPS — Hetzner Cloud CX32 (recommended shape, see §4)

| | |
|---|---|
| Price | **CX22** 2 vCPU / 4 GB / 40 GB NVMe ≈ **€3.79–4.59/mo** (EU ≈ €3.79, US Ashburn ≈ $4.59); **CX32** 4 vCPU / 8 GB / 80 GB NVMe ≈ **€5.08–8.19/mo** (EU ≈ €5–6.40, US ≈ $7.49). IPv4 +€0.50/mo in EU. 20 TB traffic included. Prices from Nov 2026 roundups — verify at hetzner.com/cloud before ordering; EU/US pricing differs. |
| OS patching | **You.** Unattended-upgrades + a monthly agent-run patch check. This is the real cost: not money, a recurring chore. Mitigate with a pinned Ubuntu 24.04 LTS image, unattended security updates, and everything in Docker Compose so a rebuild is mechanical. |
| Backups | Hetzner automatic backups = +20% of server price (~€1–1.60/mo on CX32). Plus off-site DB dumps to Cloudflare R2 (free tier, §2) — do both; a host-level snapshot and an off-site dump protect against different failures. |
| TLS | Caddy or Traefik on the box, Let's Encrypt automatic. Put Cloudflare in front with SSL mode **Full (strict)** and a Cloudflare Origin CA cert (or LE) on the origin. |
| Matrix federation / media | Full control: open 443 (federation via well-known delegation, §3) and UDP 3478/5349 + relay range for coturn. No upload-size ceiling except disk. Media on local NVMe now, R2/S3 media store later when it outgrows the disk. |
| Failure mode if host disappears | Single box = single point of failure. Hetzner as a company failing is unlikely; a single VM dying is a real (if rare) event. Recovery = re-provision from the Compose + docs in the sevyn-id repo, restore Postgres dump + media from R2, re-point DNS. Target: hours, not days. No HA at this scale — that's a deliberate, disclosed trade, not an oversight. |
| Gotchas | Hetzner popular regions sell out sometimes; US regions cost more than EU. New-account fraud checks can delay first provisioning. |

Vultr (for comparison, same class): Regular Performance 2 vCPU / 4 GB = **$20/mo**, 1 vCPU / 2 GB = $10/mo,
backups +20%. Same shape as Hetzner at ~3x the price for 4 GB. Kevon already has a Vultr
account (the dev boxes), which is a convenience point in its favour, but $20 vs ~$6–8/mo is a
big gap for identical capability. Hetzner wins on price; Vultr wins only on "account already exists."

### (b) Cloudflare Tunnel exposing services from a box

Tunnel is **ingress, not hosting** — it does not remove the need for a box somewhere. It changes
how the box is reached: cloudflared makes outbound-only connections to Cloudflare's edge, so the
box needs **zero open inbound ports** and its IP is never exposed.

| | |
|---|---|
| Price | Free (Zero Trust free tier, up to 50 users). |
| OS patching | Still you — the box underneath is still yours to patch. Tunnel saves no ops work. |
| Backups | Same as (a); Tunnel provides none. |
| TLS | Cloudflare terminates TLS at the edge; origin cert still recommended (Origin CA, free). |
| Matrix federation / media | Works for HTTPS on 443 through the Tunnel (federation via well-known delegation to `:443`). **Hard limit: 100 MB max request body through Tunnel** — Synapse's default max upload is 50 MB so this is fine today, but it caps future large media. TURN/UDP voice-video **cannot** go through a Tunnel — coturn still needs a direct UDP path (DNS-only record). |
| Failure mode | If the box dies, same as (a). If Cloudflare has an outage, everything is down even though the box is up — you add a dependency on Cloudflare's edge for all traffic. Also: Tunnel is free, but Cloudflare's ToS expects it to serve your own services, not to be a general CDN for heavy media — keep Matrix media modest or serve it DNS-only/direct. |
| Verdict | A good **addition** to (a), not a replacement: run the VPS with ports 80/443 closed and reach it only via Tunnel, hiding the origin IP entirely. Costs nothing extra. Decide at build time; it is a one-line change in the reverse-proxy setup, not an architecture decision. |

### (c) PaaS / container host — Fly.io / Render / Railway class

**Fly.io** (best of this class for this workload): pay per resource, no platform fee.
shared-cpu-1x 1 GB ≈ $6.70/mo (Ashburn), 2 GB ≈ $12.70/mo; volumes $0.15/GB/mo;
snapshots $0.08/GB/mo (first 10 GB free); egress $0.02/GB (NA/EU); dedicated IPv4 $2/mo.
Managed Postgres Basic is $38/mo — too much; you'd self-host Postgres on a Machine instead.
Realistic shape: 3 Machines (IdP ~1 GB, Synapse ~2 GB, Postgres ~1 GB) + 2 volumes +
IPv4 ≈ **$25–35/mo**, plus egress. Fly Machines can expose arbitrary TCP ports, so 8448 and
TURN UDP are possible in principle — but Fly Volumes are single-host local disks, so there is
no real HA anyway, and Synapse's stateful disk ties the app to one host. You trade OS patching
for per-service container babysitting and a metered bill that grows with every service.

**Render**: Hobby workspace $0 + compute. Web service 512 MB $7/mo, 2 GB $25/mo, 4 GB $85/mo;
managed Postgres from $6/mo (256 MB); persistent disk $0.25/GB/mo; SMTP ports blocked.
Realistic shape (IdP + Synapse 2 GB + Postgres 1 GB + disks) ≈ **$50–60/mo**, and the price
ladder jumps steeply ($25 → $85 for the next Synapse size). Render web services only expose
HTTP(S) — federation must go through the 443 well-known delegation (fine), but TURN/UDP is
not available, so Matrix voice/video calls would need a separate TURN host anyway.

| | VPS (a) | Tunnel (b) | PaaS (c) |
|---|---|---|---|
| Monthly cost at small scale | ~$6–9 | $0 on top of a box | ~$25–60 |
| Who patches the OS | You | You | Provider (host); you still patch the app |
| Backups | Snapshots + R2 dumps (you set up) | Same as (a) | Managed Postgres PITR; app disks are your problem |
| TLS | LE via Caddy (automatic) | Cloudflare edge | Automatic |
| Federation 8448 / media | Full control, no caps | 443 only; 100 MB upload cap; TURN needs direct UDP | 443 only on Render; Fly can do raw ports but volumes pin you to one host |
| Host disappears | Rebuild from repo + R2 (hours) | Same + Cloudflare dependency | Re-deploy from git (fast) but data lives in their volumes/DB — export story matters |
| Lock-in | None — plain Linux + Docker | Cloudflare edge dependency | Highest: proprietary billing, per-service pricing, data gravity |

## 2. What Cloudflare's free tier gives us, and where it bites

Already on the account (zone active, free plan): **DNS** (unlimited records), **proxy/CDN**
(unmetered), **Universal SSL**, **Tunnel** (free, unlimited tunnels), **Pages** (unlimited sites,
unlimited bandwidth, 500 builds/mo), **R2** (10 GB storage, 1M Class A / 10M Class B ops/mo,
**zero egress fees**), **Workers** (100k req/day, 10 ms CPU), **Zero Trust Access** (50 users free),
KV/D1 small allowances. R2 requires a card on file (no charge inside the free quota).

Limits that bite for an IdP + Matrix server:

1. **Proxy only speaks HTTP/HTTPS on a fixed port list** — 80/443 plus 8080/8880/2052/2082/2086/2095
   (HTTP) and 2053/2083/2087/2096/8443 (HTTPS). **Port 8448 is NOT proxied.** Federation must
   therefore run on 443 via `.well-known/matrix/server` delegation (§3), or the federation
   hostname must be DNS-only (grey cloud), which exposes the origin IP. Recommendation: 443.
2. **100 MB max upload through the proxy (and through Tunnel).** Synapse default max upload is
   50 MB, so this is fine at launch. If a future need exceeds 100 MB (large video), that path
   must bypass the proxy (DNS-only media host or chunked/resumable uploads). Not a launch blocker.
3. **WebSocket / long-poll works.** Matrix `/sync` long-polling (default 30 s timeout) sits well
   under Cloudflare's ~100 s proxy timeout; WebSockets are supported on the free plan.
4. **TURN is UDP and cannot be proxied or Tunnelled.** Voice/video calls need coturn on the VPS
   with a DNS-only record (`turn.sevynid.com`) and open UDP 3478/5349 + a UDP relay range.
   This is the one place the origin IP is necessarily exposed — acceptable, it's a relay, not the
   web origin. (Calls can launch without TURN for direct peer-to-peer, but TURN is needed the
   moment anyone is behind a restrictive NAT — i.e. most users. Budget it from the start.)
5. **No SMTP.** Cloudflare does not send mail. The IdP's transactional mail (verify/reset) needs
   an external sender from day one — a transactional-mail API (e.g. Resend/Mailgun free tier or
   Amazon SES) is a separate small decision, not part of hosting. Do not expect the VPS to send
   mail directly: port 25 is blocked by most VPS providers and deliverability from a fresh IP is
   poor. Note: this is outbound transactional mail only; it does not change the "no inbox" decision.
6. **R2 is the backup story.** 10 GB free covers Postgres dumps for a long time; media backups
   will outgrow it eventually (then $0.015/GB/mo). R2 needs billing/card setup on the account.

## 3. DNS plan for sevynid.com

Server-name decision (recommend, needs no extra approval — it is a naming choice, but flag it):
**Matrix server name = the apex, `sevynid.com`**, so users are `@user:sevynid.com` (clean,
matches the ID brand). The homeserver software itself lives on `matrix.sevynid.com` and is
reached by delegation. The alternative (`@user:matrix.sevynid.com`, no delegation) is simpler
but uglier forever — server names are effectively permanent once users exist, so choose the
apex now.

### Proposed record set (to be applied at build time, not now)

| Record | Value | Proxy | Why |
|---|---|---|---|
| `sevynid.com` A / AAAA | VPS IPv4/IPv6 | **Proxied** | Serves the apex web presence + `/.well-known/matrix/*` delegation files. Also keeps the origin IP hidden. |
| `www` CNAME | `sevynid.com` (or Pages) | Proxied | Redirect to apex. |
| `id.sevynid.com` A / AAAA | VPS IP | **Proxied** | OIDC IdP (login, signup, account pages). Proxied = WAF/DDoS + hidden origin. |
| `matrix.sevynid.com` A / AAAA | VPS IP | **Proxied** | Synapse client API + federation, both on 443. Proxied works because federation is delegated to `:443` (see below) — never needs 8448 through the proxy. |
| `turn.sevynid.com` A | VPS IP | **DNS-only** | coturn. Must be DNS-only: UDP can't be proxied, and TURN needs the real IP. |
| `_matrix._tcp.sevynid.com` SRV | `10 0 443 matrix.sevynid.com.` | n/a | Belt-and-braces federation fallback if a remote server doesn't do `.well-known` (most do; SRV is the older mechanism). Cheap insurance, add it. |
| `sevynid.com` TXT SPF | `v=spf1 -all` | n/a | "This domain sends no mail." Hard-fail. |
| `sevynid.com` TXT DMARC | `v=DMARC1; p=reject; adkim=s; aspf=s` (+ `rua=` once a reporting mailbox exists) | n/a | Reject anything claiming to be @sevynid.com that fails auth. With SPF `-all` and no DKIM signers, everything fails → everything is rejected. This is the anti-spoofing posture until real mail lands. |
| `sevynid.com` MX | `0 .` (null MX, RFC 7505) | n/a | Explicit "we accept no mail here." Better than no MX at all: no MX means senders may fall back to the A record and try delivery; null MX is unambiguous. |
| `sevynid.com` TXT CAA | `0 issue "letsencrypt.org"` | n/a | Only Let's Encrypt may issue certs for the domain. (Add Cloudflare's CA too if Origin CA certs are used — Origin CA certs are not publicly trusted and don't need CAA, but if Caddy/LE is the path, LE-only is right.) |
| `_acme-challenge` | (only during issuance if DNS-01 is ever used) | n/a | Not needed at launch — Caddy uses HTTP-01/TLS-ALPN via the proxy. |

### The `.well-known` delegation files (served from the apex, i.e. from the web server on the VPS or a Cloudflare Worker/Pages redirect)

`https://sevynid.com/.well-known/matrix/server`:
```json
{ "m.server": "matrix.sevynid.com:443" }
```

`https://sevynid.com/.well-known/matrix/client`:
```json
{
  "m.homeserver": { "base_url": "https://matrix.sevynid.com" },
  "m.identity_server": { "base_url": "https://vector.im" }
}
```
(Identity server entry: omit it, or point at vector.im as the conventional default. Do not
run our own identity server at launch — it's a separate service with its own abuse surface.
Revisit if 3PID lookups ever matter.)

Notes:
- The `.well-known` files must be served with `Access-Control-Allow-Origin: *` and a valid
  public TLS cert on the apex — federation servers validate the cert. Serving them from the VPS
  web server behind the proxy is simplest; a Cloudflare Worker is the zero-origin alternative.
- Federation discovery order (per spec): `.well-known/matrix/server` first, then SRV, then
  fallback to `sevynid.com:8448`. With the well-known file in place, 8448 is never used — but
  **do not open 8448 on the VPS firewall at all**, so the fallback path fails closed rather
  than exposing an unproxied Synapse port.
- Element X (mobile) needs the `/client` file correct — it is how clients discover the
  homeserver from just the `@user:sevynid.com` ID. Test with the Matrix Federation Tester
  (federationtester.matrix.org) before announcing anything.

### Reserved for the future mail domain

- **Apex publishes NO accepting MX** (null MX instead) and SPF `-all` + DMARC `p=reject`.
  Nothing on sevynid.com will ever receive mail until the mail service lands.
- When mail lands, per the standing recommendation it goes on a **separate mail domain**
  (e.g. `sevynmail.com` — the name was recommended, never decided) so abuse/reputation problems
  can't poison the ID domain. If Kevon instead prefers a subdomain (`mail.sevynid.com`), that
  keeps the brand but shares the apex's reputation fate — his call at the time.
- At that point the mail domain gets its own MX + SPF (`v=spf1 include:<provider> -all`) +
  DKIM + DMARC, and the apex records above stay untouched. The IdP's outbound transactional
  mail (verify/reset) is a separate, earlier need (§2.5) and should use a transactional API
  with its own sending subdomain (e.g. `mail.sevynid.com` SPF/DKIM for that provider only) —
  it does not require opening inbound mail on the apex.

## 4. Recommendation

**One Hetzner Cloud CX32 (4 vCPU / 8 GB / 80 GB NVMe) in Ashburn (US) or Falkenstein/Nuremberg
(EU), Ubuntu 24.04 LTS, everything in Docker Compose (Caddy + Postgres + IdP + Synapse + coturn),
behind Cloudflare's proxy (Full strict), with Cloudflare Tunnel as the optional origin-hiding
layer, nightly Postgres dumps + weekly media snapshots to R2, and Hetzner backups (+20%) on.**

- **Rough monthly cost: ~$8–10/mo all-in at launch** (CX32 ≈ $7.50 US / ≈ €5–6.40 EU + ~€1–1.60
  backups + $0 R2 inside free tier). Domain renewal ~$11.81/yr already owned. No other recurring
  cost at this scale. If 4 GB proves enough after tuning, CX22 drops it to ~$5–6/mo — but start
  at 8 GB; RAM is the thing Synapse punishes you for skimping on, and $2–3/mo is not worth an
  OOM during a federation spike.
- **Why this shape wins:** cheapest per GB of RAM by ~3x vs Vultr/Render; full control of ports
  (443 federation, UDP TURN) that the proxy and PaaS options can't give; no lock-in (plain Linux
  + Compose — the whole stack can be rebuilt on any provider from the repo in hours); Cloudflare
  free tier covers DNS, TLS, DDoS, CDN and off-site backups at $0; one box is operable by one
  person with agents.
- **What it costs in effort:** you own OS patching (unattended-upgrades + a recurring agent check),
  and you own the backup-restore drill (test it once, then it's a runbook). That is the honest
  price of $8/mo. The PaaS options charge $25–60/mo to take exactly this work away.

**Strongest runner-up: Fly.io.** It loses on cost (~$25–35/mo for the same three services, and
the bill grows per service), on statefulness (Synapse's disk pins it to one host — you get
PaaS pricing without PaaS resilience), and on the Postgres story (managed is $38/mo; self-hosted
on Fly is just a VPS with extra steps). It wins if Kevon ever decides he never wants to patch an
OS again — at that point the premium buys something real. For a one-man open-source project at
launch, it doesn't.

**Also worth naming:** Vultr is the "account already exists" option ($20/mo for the same 4 GB —
paying ~$12/mo extra for familiarity; not recommended unless Hetzner provisioning is blocked).
Render/Railway are the most expensive path to the same single-host reality and can't do TURN.

## 5. IdP software note (for the build phase, not a decision now)

Candidates that fit "OIDC provider + self-hosted + open": **authentik** (lightest full-featured
option, good admin UI, MIT core), **Keycloak** (most complete/battle-tested, heaviest at ~1 GB),
**Zitadel** (Go, AGPL-3.0), **Ory Hydra + Kratos** (headless Go — powerful but you build the login
UI yourself), **Rauthy** (Rust, Apache-2.0 — aligns with the Rust-default lock and is tiny, but
young/small community; needs its own evaluation before betting the account system on it).
Lean: evaluate authentik vs Rauthy first; Keycloak is the safe fallback if either disappoints.
Any of them fits on the CX32 alongside Synapse.

## 6. Things that need Kevon's word

1. **New monthly spend: ~$8–10/mo** (Hetzner CX32 + backups). Plus a **new vendor account**
   (Hetzner) if that shape is chosen — or ~$20/mo on the existing Vultr account instead.
2. **Card on file for Cloudflare R2** (free tier, no charge inside quota, but billing setup is required).
3. **Region choice: US (Ashburn, closer to Kevon/users) vs EU (cheaper).** Recommend Ashburn
   despite the small premium — latency to the primary user base matters more than ~$2/mo.
4. **Matrix server name = apex (`@user:sevynid.com`)** — effectively permanent once users exist.
   Recommend yes; the alternative is `@user:matrix.sevynid.com` forever.
5. **Transactional-mail sender** for IdP verify/reset emails (Resend/Mailgun/SES free tier) —
   small, but a new third-party account either way. Needed before signup opens, not before build.
6. **Nothing else needs his word to start building**: the domain is bought, the zone is live and
   empty, Cloudflare free tier covers the edge, and the repo (realkevonporter/sevyn-id) exists.

## 7. Sources & verification

- Zone/DNS verified read-only via `cf.py` on 2026-11-29: zone active, 0 DNS records.
- Hetzner CX22/CX32 pricing: Nov 2026 roundups (cloudpicked.com, kuberns.com, hostingtweaks.com);
  EU ≈ €3.79 / €5.08–6.39, US Ashburn ≈ $4.59 / $7.49. Verify at hetzner.com/cloud at order time.
- Vultr Regular Performance: $10 (1 vCPU/2 GB), $20 (2 vCPU/4 GB), backups +20% (ployz.dev, cloudhim.com, Nov 2026).
- Fly.io resource pricing (docs.fly.io, Oct 2026): 1 GB shared Machine $6.70/mo iad, RAM $6/GB/mo,
  volumes $0.15/GB/mo, snapshots $0.08/GB/mo, egress $0.02/GB, dedicated IPv4 $2/mo.
- Render pricing (render.com/pricing via expresstech.io/temps.sh, Oct–Nov 2026): web $7 (512 MB) /
  $25 (2 GB) / $85 (4 GB); Postgres from $6/mo; disk $0.25/GB/mo.
- Cloudflare free tier (cloudhim.com, Nov 2026; developers.cloudflare.com network-ports):
  proxy ports HTTP 80/8080/8880/2052/2082/2086/2095, HTTPS 443/2053/2083/2087/2096/8443 —
  **8448 not proxied**; 100 MB max upload; Tunnel free; R2 10 GB free, zero egress; Pages
  unlimited bandwidth, 500 builds/mo; Zero Trust 50 users free.
- Matrix federation discovery: MSC1708 / server-server spec — `.well-known/matrix/server` first,
  then `_matrix._tcp` SRV, then `<host>:8448`. Synapse docs: `server_name` + delegation.
- Synapse sizing: 2 GB min / 4 GB+ recommended; Postgres recommended; federation room joins drive
  RAM (multiple 2026 self-hosting guides; official docs: ≥1 GB free RAM to join large public rooms).
- IdP comparison: Keycloak ~512 MB–1 GB+ idle (Java/Quarkus, Apache-2.0); authentik ~150–380 MB
  (MIT core); Ory Hydra+Kratos ~45–110 MB (Apache-2.0, headless); Rauthy (Rust, Apache-2.0).
