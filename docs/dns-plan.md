# SevynOS ID — DNS plan for sevynid.com

> **PROPOSED ONLY — NOT APPLIED.** No DNS record has been written, and none
> will be until the server-name decision (open decision #3) lands and the
> build reaches step #4. This file + `../dns/records.yaml` are the plan as
> code: the exact record set to apply, so applying it later is mechanical.
>
> Zone: `29a7d5d4894d746db6e9223355375874`, status active, nameservers
> albert/dawn.ns.cloudflare.com. Verified 2026-11-29: **DNS is empty,
> 0 records.**
>
> **Ingress (decided 2026-11-30): Cloudflare Tunnel.** The KVM box's ports
> 80/443 are owned by Headscale, so the stack cannot serve HTTP(S) directly.
> `cloudflared` runs on the box and forwards to Caddy on `:8080` inside the
> Docker network; TLS terminates at the Cloudflare edge. Every proxied record
> below is a CNAME to `<tunnel-id>.cfargotunnel.com` — the tunnel id is filled
> in at tunnel creation (runbook step 4). Only TURN stays DNS-only, pointing
> at the box IP, because UDP cannot be proxied or Tunnelled.

## Deployment target (decided 2026-11-29)

The current KVM bare-metal box, **45.77.162.169**, hosts the stack for now.
All proxied records below point at the Tunnel, not at the box IP — the box IP
appears only in the DNS-only TURN record. If the host moves, the Tunnel
moves with it (a new tunnel + the same CNAMEs); that is the point of
rebuilding from the repo on any OS anytime. Hetzner CX32 / Vultr / Fly.io are
move-to options, not the plan.

## Proposed record set

| Record | Value | Proxy | Why |
|---|---|---|---|
| `sevynid.com` CNAME | `<tunnel-id>.cfargotunnel.com` | **Proxied** | Apex web presence + `/.well-known/matrix/*` delegation files. Via the Tunnel; the origin IP stays hidden. |
| `www` CNAME | `<tunnel-id>.cfargotunnel.com` | Proxied | Redirect to apex. |
| `id.sevynid.com` CNAME | `<tunnel-id>.cfargotunnel.com` | **Proxied** | Redirect to the sign-in page on `auth.sevynid.com` (hostname swap, 2026-12-02 — was the OIDC IdP). |
| `auth.sevynid.com` CNAME | `<tunnel-id>.cfargotunnel.com` | **Proxied** | OIDC IdP (login, signup, account pages). |
| `mas.sevynid.com` CNAME | `<tunnel-id>.cfargotunnel.com` | **Proxied** | MAS (Matrix auth). |
| `matrix.sevynid.com` CNAME | `<tunnel-id>.cfargotunnel.com` | **Proxied** | Synapse client API + federation, both on 443. Proxied works because federation is delegated to `:443` — never needs 8448 through the proxy. |
| `turn.sevynid.com` A | `45.77.162.169` | **DNS-only** | coturn. Must be DNS-only: UDP can't be proxied, and TURN needs the real IP. This is the one place the box IP is publicly visible. |
| `_matrix._tcp.sevynid.com` SRV | `10 0 443 matrix.sevynid.com.` | n/a | Belt-and-braces federation fallback if a remote server doesn't do `.well-known` (most do; SRV is the older mechanism). |
| `sevynid.com` TXT SPF | `v=spf1 -all` | n/a | "This domain sends no mail." Hard-fail. |
| `sevynid.com` TXT DMARC | `v=DMARC1; p=reject; adkim=s; aspf=s` (+ `rua=` once a reporting mailbox exists) | n/a | Reject anything claiming to be @sevynid.com that fails auth. With SPF `-all` and no DKIM signers, everything fails → everything is rejected. Anti-spoofing until real mail lands. |
| `sevynid.com` MX | `0 .` (null MX, RFC 7505) | n/a | Explicit "we accept no mail here." Better than no MX at all: no MX means senders may fall back to the A record and try delivery; null MX is unambiguous. |
| `sevynid.com` TXT CAA | `0 issue "letsencrypt.org"` | n/a | Only Let's Encrypt may issue certs for the domain. (Add Cloudflare's CA too if Origin CA certs are used — Origin CA certs are not publicly trusted and don't need CAA, but if Caddy/LE is the path, LE-only is right.) |

Notes:

- **AAAA records: TBD.** The KVM box's stable IPv6 (if any) is confirmed at
  provisioning; AAAA records are added then, or omitted if the host has no
  stable IPv6. No AAAA is better than a wrong AAAA.
- **`_acme-challenge`: not needed at launch** — TLS terminates at the
  Cloudflare edge; Caddy serves plain HTTP behind the Tunnel. Only add if
  DNS-01 is ever used.
- **Do not open 8448 on the host firewall at all**, so the federation fallback
  path fails closed rather than exposing an unproxied Synapse port.
- **Org-domain verification TXT: not in the record set yet.** Zitadel issues
  the value when the org domain is verified (runbook step 6); it makes the
  login name `kevon@sevynid.com` instead of `kevon@<org>`. Record it in
  `dns/records.yaml` once issued.

## The `.well-known` delegation files

Served from the apex by Caddy behind the Cloudflare Tunnel, with
`Access-Control-Allow-Origin: *` and a valid public TLS cert on the apex —
federation servers validate the cert.

`https://sevynid.com/.well-known/matrix/server`:

```json
{ "m.server": "matrix.sevynid.com:443" }
```

`https://sevynid.com/.well-known/matrix/client`:

```json
{
  "m.homeserver": { "base_url": "https://matrix.sevynid.com" }
}
```

Identity server entry: omit it, or point at vector.im as the conventional
default. Do not run our own identity server at launch — it's a separate
service with its own abuse surface. Revisit if 3PID lookups ever matter.

Federation discovery order (per spec): `.well-known/matrix/server` first, then
SRV, then fallback to `sevynid.com:8448`. With the well-known file in place,
8448 is never used. Element X (mobile) needs the `/client` file correct — it
is how clients discover the homeserver from just the `@user:sevynid.com` ID.
Test with the Matrix Federation Tester (federationtester.matrix.org) before
announcing anything.

## Reserved for the future mail domain

- **Apex publishes NO accepting MX** (null MX instead) and SPF `-all` +
  DMARC `p=reject`. Nothing on sevynid.com will ever receive mail until the
  mail service lands.
- When mail lands, per the standing recommendation it goes on a **separate
  mail domain** (e.g. `sevynmail.com` — the name was recommended, never
  decided) so abuse/reputation problems can't poison the ID domain. If Kevon
  instead prefers a subdomain (`mail.sevynid.com`), that keeps the brand but
  shares the apex's reputation fate — his call at the time.
- At that point the mail domain gets its own MX + SPF
  (`v=spf1 include:<provider> -all`) + DKIM + DMARC, and the apex records
  above stay untouched. The IdP's outbound transactional mail (verify/reset)
  is a separate, earlier need and should use a transactional API with its own
  sending subdomain (e.g. `mail.sevynid.com` SPF/DKIM for that provider
  only) — it does not require opening inbound mail on the apex.

## Server-name decision (open — blocks applying this plan)

This plan assumes **server name = apex** (`@user:sevynid.com`), the
recommendation. The alternative (`@user:matrix.sevynid.com`, no delegation)
is simpler but uglier forever — server names are effectively permanent once
users exist. If the decision goes the other way, change `server_name` in
`config/synapse/homeserver.yaml.template`, the `m.server` / `m.homeserver`
values above, and the SRV record together.
