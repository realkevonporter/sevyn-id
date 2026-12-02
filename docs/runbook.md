# SevynOS ID — box runbook

Deploy the pinned stack on the KVM bare-metal box (45.77.162.169) and bring
up the first two accounts. Read the whole runbook once before starting —
the deploy is two-phase (Zitadel first, then MAS + Synapse) and the order
matters.

**Prerequisites:** PR #2 (pinned stack) and PR #3 (DNS as code) merged to
main. Nothing here deploys itself. **Never print a secret, key, or token** —
in a chat, a log, or a screenshot. The `.env` file and `secrets/` hold the
real values; the repo holds templates only.

**Never run `docker compose down -v`** on this stack — it destroys the
Postgres volume, and with it every account. `down` (no `-v`) is safe;
`stop`/`start` are safe.

## 0. Connect

```sh
ssh -o IdentitiesOnly=yes -o UserKnownHostsFile=/root/.ssh/known_hosts \
  -o StrictHostKeyChecking=yes -i /home/hatch/.ssh/id_ed25519 root@45.77.162.169
```

Host key fingerprint (ED25519) must be
`SHA256:oeR+9E/Qpkrz/uMdxQEfksxLIQVDFyVmtNRHqoa0D40`. If
`/root/.ssh/known_hosts` is missing the entry (it gets wiped when the
sandbox VM is replaced), re-keyscan and verify the fingerprint before
trusting it:

```sh
ssh-keyscan -t ed25519 45.77.162.169 >> /root/.ssh/known_hosts
ssh-keygen -lf /root/.ssh/known_hosts   # compare against the fingerprint above
```

## 1. Box prep (once)

Docker 29.1.3 is already on the box. The Compose **plugin** is not (only
the old `docker-compose` 1.29.2 from apt) — install the v2 plugin binary:

```sh
mkdir -p /usr/local/lib/docker/cli-plugins
curl -SL https://github.com/docker/compose/releases/download/v5.8.1/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
docker compose version   # expect: Docker Compose version v5.8.1
```

Check the other tools the deploy needs (Ubuntu 24.04 ships all of these by
default; install only what's missing):

```sh
which git python3 openssl curl jq dig || apt-get update && apt-get install -y git python3 openssl curl jq dnsutils
```

Firewall — TURN needs its ports. The host port + relay range are
configurable (.env: COTURN_HOST_PORT, COTURN_RELAY_MIN_PORT,
COTURN_RELAY_MAX_PORT; defaults 3478 + 49152-65535). The dev box overrides
them to 3479 + 61000-61199: Headscale's embedded DERP owns host UDP 3478,
and the full relay range collides with the box's ephemeral port range
(Docker binds the whole range at container start, so any in-use port
fails the container).

```sh
ufw allow 3479/tcp
ufw allow 3479/udp
ufw allow 61000:61199/udp
ufw status   # expect 22, 80, 443 tcp; 3479 tcp+udp; 61000:61199/udp
```

Do **not** open 8448. Federation goes through `:443` via the Tunnel; 8448
stays closed so the fallback path fails closed.

## 2. Clone + render configs

```sh
git clone https://github.com/realkevonporter/sevyn-id.git /opt/sevyn-id
cd /opt/sevyn-id
cp .env.example .env
./scripts/render-configs.py
```

What that does: generates every `CHANGEME` secret into `.env` (Postgres
passwords, Zitadel masterkey — exactly 32 chars, never changeable after
first boot — MAS encryption key + signing keys, Synapse secrets, TURN
secret), renders `config/mas/config.yaml`,
`config/synapse/homeserver.yaml`, `config/coturn/turnserver.conf`, and
`config/stalwart/bootstrap.json` from their templates, and refuses to
finish if any placeholder remains.

It **skips the MAS config** on this first run — the Zitadel OIDC client
doesn't exist yet (step 6). That is expected; the message says so.

Verify the render before going further:

```sh
grep -rn "CHANGEME" .env config/mas/config.yaml config/synapse/homeserver.yaml config/coturn/turnserver.conf config/stalwart/bootstrap.json || echo "no placeholders left (MAS config skipped, as expected)"
ls -l config/synapse/   # homeserver.yaml exists; sevynid.com.signing.key does NOT yet (step 7)
```

Check the stack validates before any container starts:

```sh
docker compose config -q && echo "compose file OK"
```

## 3. Confirm the box is quiet enough

The box also runs the 6 CI runners + Headscale. The ID stack is small
(~2 GB RAM at rest), but don't start it mid-CI-storm if it can wait:

```sh
docker ps --format '{{.Names}} {{.Status}}'   # what is running
free -h; df -h /   # expect several GB free RAM, tens of GB free disk
ss -ltnp | grep -E ':(80|443)\b'   # expect Headscale on 80/443 — that is why we Tunnel
```

## 4. Tunnel + DNS (from any machine with the Cloudflare helper)

The helper is `~/workspace/custom-connectors/custom.cloudflare/bin/cf.py`
(Cloudflare account `38eeaf1bae65be7c19709b7fc5b3edf5`, zone
`29a7d5d4894d746db6e9223355375874`). The Tunnel is created once; the token
and tunnel id are then written into the repo's DNS plan and the box `.env`.

**4a. Create the Tunnel** (named `sevynid`, Cloudflare account above):

```sh
# POST /accounts/38eeaf1bae65be7c19709b7fc5b3edf5/cfd_tunnel  {"name": "sevynid"}
python3 cf.py cf-post /accounts/38eeaf1bae65be7c19709b7fc5b3edf5/cfd_tunnel tunnel-create.json
```

Record the returned tunnel `id` and `token`. The token is a secret — it
goes into the box `.env` only, never into the repo or a chat.

**4b. Set the Tunnel ingress** (PUT
`/accounts/{account}/cfd_tunnel/{tunnel_id}/configurations`):

```json
{ "config": { "ingress": [
    { "hostname": "sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "www.sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "id.sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "auth.sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "mas.sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "mail.sevynid.com", "service": "http://caddy:8080" },
    { "hostname": "matrix.sevynid.com", "service": "http://caddy:8080" },
    { "service": "http_status:404" }
] } }
```

**4c. Put the token on the box** (SSH, in `/opt/sevyn-id`):

```sh
# Edit .env: set CLOUDFLARED_TUNNEL_TOKEN to the token from 4a.
# Also fill dns/records.yaml's tunnel_id / tunnel_target in the REPO
# (separate commit) so the plan as code matches what was applied.
```

**4d. Apply the DNS records** from `dns/records.yaml` (apex, www, id,
auth, mas, matrix, mail as CNAMEs to `<tunnel-id>.cfargotunnel.com`, proxied; turn as
a DNS-only A record to 45.77.162.169; SRV, null MX, SPF, DMARC, CAA as
written). Then verify each one resolves:

```sh
for h in sevynid.com www.sevynid.com id.sevynid.com auth.sevynid.com mas.sevynid.com matrix.sevynid.com mail.sevynid.com; do
  dig +short "$h" | head -3
done
dig +short turn.sevynid.com   # expect 45.77.162.169
```

DNS can take minutes to propagate; the proxied CNAMEs resolve through
Cloudflare immediately for most resolvers.

## 5. Phase 1 — Postgres + Zitadel + Caddy + cloudflared

```sh
cd /opt/sevyn-id
docker compose up -d postgres zitadel-api zitadel-login caddy cloudflared
docker compose ps   # wait until zitadel-api / zitadel-login show (healthy)
```

First boot takes a few minutes: Postgres runs `config/postgres/init.sh`
(creates the `zitadel`, `mas`, `synapse` roles + databases — this runs
**only** on the first boot of an empty volume), Zitadel runs its first
instance setup (org "SevynOS", admin user `kevon`, admin service account +
PAT). Watch it:

```sh
docker compose logs -f zitadel-api   # Ctrl-C once the setup lines pass
```

Verify from the outside (the Tunnel must be up — if `cloudflared` is not
connected, nothing below answers):

```sh
curl -s -o /dev/null -w '%{http_code}\n' https://auth.sevynid.com/ui/v2/login/healthy   # expect 200
curl -s https://sevynid.com/.well-known/matrix/server   # expect {"m.server":"matrix.sevynid.com:443"} — Caddy serves this statically from phase 1 on
```

Then sign in to the Zitadel console at `https://auth.sevynid.com` as
`kevon` with the `ZITADEL_ADMIN_PASSWORD` from `.env`. You should land in
the Console as the org owner.

**If the login page doesn't load:** `docker compose logs cloudflared`
(tunnel connected?), `docker compose logs caddy` (is Caddy up and routing?),
`docker compose ps` (are zitadel-api/login healthy?). The Tunnel token in
`.env` is the usual suspect — a wrong token makes cloudflared retry
forever without an error on the public side.

## 6. Zitadel setup — org domain + the MAS OIDC client

Do this in the Zitadel console (signed in as `kevon`).

**6a. Verify the org domain** (makes the login name `kevon@sevynid.com`
instead of `kevon@<org>`):

1. Console → organization "SevynOS" → settings → add domain `sevynid.com`.
2. Zitadel issues a TXT verification value — add it as a TXT record on
   `sevynid.com` in Cloudflare, then verify in the console.
3. Record the TXT value in `dns/records.yaml` (separate commit) so the
   plan as code stays complete.
4. Note: on the 2026-11-30 deploy the domain verified immediately when
   added via the Management API (no TXT record was ever issued or
   needed — Zitadel marked it verified on add). If the console asks for
   a TXT value, follow steps 2–3 above.
5. Fallback if verification ever fails: the account still works — username
   `kevon` with email `kevon@sevynid.com` marked verified. The Matrix ID
   is unaffected either way (it comes from the `preferred_username` claim,
   not the domain).

**6b. Register the MAS OIDC client:**

1. Console → Applications → New → **Web**, name `mas`.
2. Grant type **Authorization Code**, response type **Code**.
3. Redirect URIs: `https://mas.sevynid.com/upstream/callback/01M8NT4NX1VQTRATQP5F0KYX5J`
   (exactly — the provider id in the MAS config is the ULID
   `01M8NT4NX1VQTRATQP5F0KYX5J`, not a name; MAS requires a ULID. See the
   comment on `upstream_oauth2.providers.0.id` in
   `config/mas/config.yaml.template`.)
4. Post-logout redirect URI: `https://mas.sevynid.com/`.
5. Note the **client id** and **client secret** (secret shown once).

**6c. Render the MAS config** (SSH, in `/opt/sevyn-id`):

```sh
# Edit .env: MAS_ZITADEL_CLIENT_ID=<id from 6b>, MAS_ZITADEL_CLIENT_SECRET=<secret from 6b>
./scripts/render-configs.py   # now renders config/mas/config.yaml
ls -l config/mas/config.yaml  # expect it to exist now
docker compose config -q && echo "compose file OK"
```

If Zitadel ever rejects the login with a PKCE error, that is the first
thing to check — the MAS config authenticates with
`client_secret_basic`; the app must not require PKCE.

## 7. Phase 2 — MAS + Synapse

**7a. Generate the Synapse signing key** (once — it is a secret,
git-ignored, 600 perms). The key filename is
`sevynid.com.signing.key` (it matches `signing_key_path` in
`homeserver.yaml`):

```sh
cd /opt/sevyn-id
# --entrypoint python: the synapse image entrypoint rejects `python ...`
# as an execution mode ("Unknown execution mode 'python'").
# --no-deps: a plain `run` starts synapse's depends_on services (mas), and
# Docker creates a DIRECTORY at the not-yet-rendered
# config/mas/config.yaml bind-mount, which then blocks render-configs.py.
docker compose run --rm --no-deps --entrypoint python synapse \
  -m synapse.app.homeserver \
  --config-path /data/homeserver.yaml --generate-keys
ls -l config/synapse/sevynid.com.signing.key   # expect -rw-------
```

**7b. Migrate the MAS database, then start the rest:**

```sh
# --no-deps for the same reason as 7a: mas is already up or starts on its
# own below; the migrate only needs postgres, which is already running.
docker compose run --rm --no-deps mas database migrate
# One-time: the synapse-media volume must be owned by UID 991 (Synapse
# runs as 991:991 and the volume starts root-owned — Synapse fails with a
# permission error on /data/media_store otherwise). The render script
# chowns the config + signing key; the volume it cannot see from the repo.
chown 991:991 /var/lib/docker/volumes/sevyn-id-synapse-media/_data
docker compose up -d mas synapse coturn
docker compose ps   # all 9 services up; zitadel-api/login (healthy)
```

**7c. Verify from the outside:**

```sh
curl -s https://mas.sevynid.com/.well-known/openid-configuration | head -c 300
# expect JSON with "issuer": "https://mas.sevynid.com/"
curl -s https://matrix.sevynid.com/_matrix/client/versions
# expect {"versions": ["r0.0.1", ...]}
curl -s https://sevynid.com/.well-known/matrix/server
# expect {"m.server": "matrix.sevynid.com:443"}
curl -s https://sevynid.com/.well-known/matrix/client
# expect {"m.homeserver": {"base_url": "https://matrix.sevynid.com"}}
```

**If Synapse won't start:** `docker compose logs synapse` — the usual
causes are a missing signing key (7a), the MAS secret mismatch between
`config/mas/config.yaml` (`matrix.secret`) and
`config/synapse/homeserver.yaml` (`matrix_authentication_service.secret`),
or Postgres not ready. **If MAS won't start:** `docker compose logs mas`
— the usual causes are the Zitadel client id/secret (6b/6c) or the
upstream issuer URL.

## 8. First accounts

Dev scope is two accounts: Kevon's + one test account. Registration stays
closed (`enable_registration: false` in Synapse; MAS
`policy.registration.require_email: true` for any future open signup).

**Kevon's account** already exists — it was created by Zitadel's first
instance (username `kevon`, org "SevynOS", email
`kevonporter@outlook.com`, verified). Its Matrix ID is created on first
Matrix login:

1. Install **Element X** (iOS/Android).
2. Add account → custom homeserver → `https://matrix.sevynid.com` →
   sign in with SevynOS ID (SSO) → Zitadel login as `kevon`.
3. The Matrix ID should be `@kevon:sevynid.com` (localpart `kevon`,
   from the `preferred_username` claim with the `@sevynid.com` stripped).

**Test account** — create it in the Zitadel console (Users → New):
username `test`, a real email Kevon controls, email marked verified, a
password set. Then the same Element X flow → `@test:sevynid.com`.

**Prove it works:**

1. Both accounts sign in to Element X.
2. `@kevon:sevynid.com` and `@test:sevynid.com` DM each other — a message
   sent from one arrives on the other.
3. Federation proof (optional at this stage): from the test account, join
   a public room on matrix.org (e.g. `#test:matrix.org`) — if it joins,
   federation is live. The Federation Tester
   (federationtester.matrix.org, server name `sevynid.com`) is the
   outside-in check.

## 9. Day-to-day

```sh
cd /opt/sevyn-id
docker compose ps                    # status of all 9 services
docker compose logs -f <service>     # follow one service's logs
docker compose pull && docker compose up -d   # update images (pins in .env)
docker compose restart <service>     # restart one service
```

**Backups (provisioning step, not yet done):** nightly Postgres dumps to
R2. Until that lands, the only copy of the accounts is the `sevyn-id-pgdata`
Docker volume on this box — do not delete the volume, do not
`down -v`, and do not destroy the box without exporting it first:

```sh
docker compose exec postgres pg_dumpall -U sevynid > /root/sevynid-backup.sql
```

**Secrets inventory (where the real values live — nowhere else):**
`/opt/sevyn-id/.env`, `/opt/sevyn-id/secrets/mas/*`,
`/opt/sevyn-id/config/synapse/sevynid.com.signing.key`, and the Tunnel token in
`.env`. Zitadel's masterkey can never change after first boot — if it is
lost, the encrypted data is unrecoverable; keep an offline copy somewhere
safe.

## 10. Mail — Stalwart (Piece A, mail v1)

Stalwart 1.2.2 is the mail server (Rust, one container: SMTP + IMAP/JMAP
+ admin UI). Piece A is deliberately small: the service boots and the
admin UI answers. Nothing more yet.

**What Piece A does NOT include** (later pieces): no accounts or
mailboxes, no OIDC directory against Zitadel (Piece D), no DKIM signing
(Piece F), no Resend relay route (Piece F), no quotas (Piece D), no spam
tuning (Piece G), no DNS records (Piece B), no TLS certificate (see
"TLS" below). Do not try to send or receive real mail yet — there is
no domain, no account, and no certificate.

### 10a. Service and ports

| Item | Value |
|---|---|
| Image | `stalwartlabs/stalwart:v1.2.2` (`.env`: `STALWART_IMAGE`) |
| Container user | UID 2000 (`stalwart`) |
| Config volume | `sevyn-id-stalwart-etc` → `/etc/stalwart` (named volume, writable — the server writes `config.json` there itself) |
| Data volume | `sevyn-id-maildata` → `/var/lib/stalwart` (named volume, RocksDB) |
| Published host ports | `25` (SMTP), `587` (submission), `993` (IMAPS) |
| Internal only | `8080` (admin UI / JMAP HTTP) — on the `sevynid` network, never published |

**The 1.x config model — read this before touching the config.** Stalwart
1.x has no `config.toml`. Its configuration lives in its data store; the
only file is `/etc/stalwart/config.json`, which holds just the data-store
settings (`{"@type":"RocksDb","path":"/var/lib/stalwart/"}`) and is written
by the server itself when the setup completes. The setup is completed
either through the setup wizard or by submitting the **Bootstrap object**
to the JMAP API (10d below). The repo holds that object as code in
`config/stalwart/bootstrap.json.template`, rendered by
`scripts/render-configs.py` to `config/stalwart/bootstrap.json`
(git-ignored). The template is pure JSON with no comments — JSON has no
comment syntax, and the render script would copy `#` lines into the
output and break parsing. The fields, and why each is set this way:

| Field | Value | Why |
|---|---|---|
| `defaultHostname` | `mx.sevynid.com` | The MX host (also the PTR target, SCOPE §6). Used in SMTP greetings, headers, and cert requests. |
| `defaultDomain` | `sevynid.com` | The mail domain — the part after `@`. |
| `requestTlsCertificate` | `false` | ACME is deferred to the TLS piece (below). With manual DNS the server would try TLS-ALPN-01 on port 443, which Headscale owns — the order would fail and retry forever. |
| `generateDkimKeys` | `false` | DKIM is Piece F. Keys are generated there, once the DNS piece can publish them. |
| `dataStore` | RocksDB at `/var/lib/stalwart/` | The default; the named volume. No Postgres — Stalwart uses its own store. |
| `directory` | `Internal` | The wizard default. The OIDC directory against Zitadel is Piece D; until then the internal directory holds the admin account. |
| `tracer` | `Stdout`, no ANSI | Docker reads logs from the console (`docker compose logs`). A `Log` file tracer would write to `/var/log/stalwart/`, which does not exist in the container. |
| `dnsServer` | `Manual` | DNS records are managed by hand in Piece B. Automatic (Cloudflare) DNS management arrives with the TLS piece. |

**587 has no listener yet — expected.** The 1.x default listener set is
25/465/993/995/4190/443/8080 (no 587, no 143). Port 587 is published now
so the mapping exists, but a connection to it is refused until the
submission listener is added in a later piece. Do not "fix" this at
deploy time.

### 10b. Firewall

```sh
ufw allow 25/tcp
ufw allow 587/tcp
ufw allow 993/tcp
ufw status   # expect 22, 80, 443 tcp; 25, 587, 993 tcp; 3479 tcp+udp; 61000:61199/udp
```

### 10c. First boot — capture the bootstrap password

On first start the server finds no `config.json`, so it starts in
**bootstrap mode**: no mail services, only the setup wizard on plain HTTP
`:8080` inside the network. It creates a temporary admin account (`admin`,
random 16-char password) and prints it **once** to container stderr:

```sh
cd /opt/sevyn-id
docker compose up -d stalwart
docker compose logs stalwart 2>&1 | grep -A8 'bootstrap mode'
# expect the "Stalwart bootstrap mode - temporary administrator account" block
```

**Never print that password** — not in chat, not in a log, not in a
screenshot. Capture it into a shell variable for the next step (do not
echo it), and know it regenerates on every restart while the server is
still in bootstrap mode — only the most recent block is valid:

```sh
BOOTSTRAP_PASSWORD=$(docker compose logs stalwart 2>&1 | grep -A8 'bootstrap mode' | grep 'password:' | awk '{print $2}')
```

### 10d. Submit the bootstrap (scripted path)

The rendered `config/stalwart/bootstrap.json` is the Bootstrap object.
Submit it to the JMAP API over the container network with HTTP Basic auth
as the temporary admin (Basic auth works for the JMAP API, including in
bootstrap mode). `curl` runs on the **box**, against the container's
network address — the stalwart image itself has no curl:

```sh
cd /opt/sevyn-id
./scripts/render-configs.py   # renders config/stalwart/bootstrap.json (no env keys needed)
STALWART_IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose ps -q stalwart)")
jq -n --slurpfile b config/stalwart/bootstrap.json \
  '{using: ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"],
    methodCalls: [["x:Bootstrap/set", {update: {singleton: $b[0]}}, "c1"]]}' \
  > /tmp/stalwart-bootstrap-request.json
curl -s -u "admin:${BOOTSTRAP_PASSWORD}" -H 'Content-Type: application/json' \
  --data-binary @/tmp/stalwart-bootstrap-request.json \
  "http://${STALWART_IP}:8080/jmap/"
rm /tmp/stalwart-bootstrap-request.json
# expect a JSON response with no "error" in the methodResponses — a
# "notUpdated" entry means the object was rejected; read its description.
```

**Wizard alternative** (same values as the template — hostname
`mx.sevynid.com`, domain `sevynid.com`, RocksDB defaults, internal
directory, Console logging, manual DNS, TLS cert OFF, DKIM keys OFF):
reach `:8080` through an SSH tunnel to the container address, then open
the wizard in a browser:

```sh
ssh -L 8080:${STALWART_IP}:8080 root@45.77.162.169
# then open http://127.0.0.1:8080/admin locally, sign in as admin
# with the temporary password from 10c
```

### 10e. Restart and verify

The server keeps running in bootstrap mode until it is restarted — the
wizard/API submission only writes the config:

```sh
docker compose restart stalwart
docker compose ps   # stalwart shows (healthy) — the image's own healthcheck polls /healthz/live
docker compose exec caddy wget -q -O /dev/null http://stalwart:8080/healthz/live && echo "stalwart answers on :8080"
docker compose logs stalwart | tail -20   # no "Startup failed" lines
```

That is the Piece A acceptance: the container starts, the healthcheck
goes green, and the admin listener answers inside the network. Two
things that look like failures but are not: (1) signing in to the WebUI
over plain HTTP on `:8080` after the restart fails with `Unknown client
id` — in normal operation the WebUI only accepts sign-in over HTTPS on
the server hostname, which does not exist until the TLS piece; (2) a
connection to host port 587 is refused — no submission listener yet
(10a).

### TLS — recommendation for the mail ports (researched, not yet built)

**Recommended approach: Stalwart's built-in ACME with the DNS-01
challenge via Cloudflare** (a later piece wires it; nothing in Piece A
implements it).

Why this one: the box's host ports 80/443 are owned by Headscale, so
ACME HTTP-01 (needs port 80 reachable) and TLS-ALPN-01 (needs port 443
reachable) cannot work for Stalwart at all. DNS-01 proves control of the
domain by publishing a temporary TXT record through the Cloudflare API,
so validation needs no inbound connection on any port — Stalwart can
keep issuing and renewing its own certificate for IMAPS (993) and
submission (587) while Headscale keeps 443. This is Stalwart's
documented path for exactly this situation (a reverse proxy owning 443
on the same machine): a Cloudflare DNS provider object plus an ACME
provider object with `challengeType: Dns01`, with the Domain's
`dnsManagement` and `certificateManagement` both set to Automatic.
The certificate must cover both `mx.sevynid.com` and `imap.sevynid.com`
(the MX hostname and the IMAP hostname from SCOPE §6). It needs a
Cloudflare API token scoped to the `sevynid.com` zone with DNS edit
permission — a secret, kept in `.env` / the server, never in git.

Alternatives considered and not recommended: **certbot with the
Cloudflare DNS plugin on the host** — it works, but it is a second
certificate pipeline (host cron, cert files synced into the container,
reloads on renewal) for a job Stalwart already does natively against the
same Cloudflare zone; and **copying Caddy-issued certs into Stalwart** —
same file-sync problem, and Caddy's certs cover the Tunnel hostnames,
not the mail hostnames.

Until the TLS piece lands, the 993 (and 465) listeners present
Stalwart's self-signed `localhost` certificate. Clients will warn.
**Do not accept the warning and do not point real mail clients at 993
yet.** One gotcha for the TLS piece, from operators' notes: ACME
issuance runs as a scheduled `AcmeRenewal` task, not at boot — if no
task is queued, nothing happens and no log line says so. If the
certificate does not arrive, check Management › Tasks › Scheduled and
trigger `AcmeRenewal` by hand.

### Volumes — do not destroy

```sh
# NEVER run `docker compose down -v`: it destroys sevyn-id-maildata
# (all mail + the stored config) and sevyn-id-stalwart-etc (config.json).
# Losing sevyn-id-stalwart-etc alone re-triggers the setup wizard on the
# next start even though the data store is intact — recover by restoring
# config.json (it holds only {"@type":"RocksDb","path":"/var/lib/stalwart/"})
# into the volume, not by re-running the wizard against the existing store
# (the wizard refuses a non-empty store).
```

**Backups are still owed** (SCOPE §7): no backup story exists for mail
yet, and mail must not launch for real users before one does. The backup
+ restore drill is its own later piece and a launch gate.

## Troubleshooting

| Symptom | First check |
|---|---|
| Nothing public answers | `docker compose logs cloudflared` — tunnel connected? Token right? |
| `auth.sevynid.com` 502/blank | `docker compose ps` — zitadel-api/login healthy? `docker compose logs caddy` |
| Zitadel login loops / 500 | `docker compose logs zitadel-api` — first-instance setup finished? Masterkey 32 chars? |
| MAS login fails at Zitadel | Redirect URI exact match (`.../upstream/callback/01M8NT4NX1VQTRATQP5F0KYX5J`)? Client id/secret in `.env` + config re-rendered? |
| Synapse won't start | Signing key exists (7a)? MAS secret matches on both sides? Permission error on /data — config/key chown (render) + media-volume chown (7b)? `docker compose logs synapse` |
| Element X can't find the homeserver | `curl https://sevynid.com/.well-known/matrix/client` — Caddy serving it? DNS CNAMEs resolving (step 4d)? |
| Voice/video calls fail | `turn.sevynid.com` resolves to the box IP? UFW host port + relay range open (step 1)? `turn_allow_guests: false` is intended — guests can't use TURN |
| `docker compose` not found | Step 1 — the plugin binary, not apt's `docker-compose` 1.29.2 |
| Postgres init didn't run | `init.sh` runs only on the first boot of an empty volume — if the volume already exists, roles/DBs must be created by hand |
| Stalwart exits at start | `docker compose logs stalwart` — a config that cannot be read stops it with `Startup failed: Failed to read/parse data store settings`; a data directory owned by another user also stops it — `chown 2000:2000` the two volume dirs (`/var/lib/docker/volumes/sevyn-id-maildata/_data` and `.../sevyn-id-stalwart-etc/_data`) and restart |
| Stalwart shows the setup wizard again | `/etc/stalwart/config.json` is missing (volume not mounted / deleted) — restore the file into the volume (§10, "Volumes"); do NOT re-run the wizard against the existing store |
| Stalwart bootstrap password rejected | It regenerates on every bootstrap-mode restart — only the most recent block in `docker compose logs stalwart` is valid (§10c) |
| Port 587 connection refused | Expected until the submission listener is added in a later piece — the 1.x default listeners have no 587 (§10a) |
| `/admin` returns 404 | The server downloads the WebUI from GitHub at first start and the download failed (outbound HTTPS blocked) — the log holds a `resource.error` event |
| IMAPS (993) certificate warning | Expected until the TLS piece (§10, "TLS") — the server presents a self-signed `localhost` cert; do not accept the warning, do not use 993 from real clients yet |

## Not in this runbook (separate work)

- Transactional-mail sender (open decision) — needed before signup
  opens, not before build. The first accounts are created by the admin
  with verified emails.
- `turns:` (TLS TURN) — needs a cert on coturn; follow-up.
- LiveKit + `lk-jwt-service` (Element Call voice/video) — calls step.
- MAS worker process — `server` only for v1.
- Backups — nightly Postgres dumps to R2 (provisioning step).
- Hardening + backup-restore drill before any real user is invited.
