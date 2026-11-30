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
`config/synapse/homeserver.yaml`, and `config/coturn/turnserver.conf` from
their templates, and refuses to finish if any placeholder remains.

It **skips the MAS config** on this first run — the Zitadel OIDC client
doesn't exist yet (step 6). That is expected; the message says so.

Verify the render before going further:

```sh
grep -rn "CHANGEME" .env config/mas/config.yaml config/synapse/homeserver.yaml config/coturn/turnserver.conf || echo "no placeholders left (MAS config skipped, as expected)"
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
auth, matrix as CNAMEs to `<tunnel-id>.cfargotunnel.com`, proxied; turn as
a DNS-only A record to 45.77.162.169; SRV, null MX, SPF, DMARC, CAA as
written). Then verify each one resolves:

```sh
for h in sevynid.com www.sevynid.com id.sevynid.com auth.sevynid.com matrix.sevynid.com; do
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
curl -s -o /dev/null -w '%{http_code}\n' https://id.sevynid.com/ui/v2/login/healthy   # expect 200
curl -s https://sevynid.com/.well-known/matrix/server   # expect {"m.server":"matrix.sevynid.com:443"} — Caddy serves this statically from phase 1 on
```

Then sign in to the Zitadel console at `https://id.sevynid.com` as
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
3. Redirect URIs: `https://auth.sevynid.com/upstream/callback/01M8NT4NX1VQTRATQP5F0KYX5J`
   (exactly — the provider id in the MAS config is the ULID
   `01M8NT4NX1VQTRATQP5F0KYX5J`, not a name; MAS requires a ULID. See the
   comment on `upstream_oauth2.providers.0.id` in
   `config/mas/config.yaml.template`.)
4. Post-logout redirect URI: `https://auth.sevynid.com/`.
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
docker compose ps   # all 8 services up; zitadel-api/login (healthy)
```

**7c. Verify from the outside:**

```sh
curl -s https://auth.sevynid.com/.well-known/openid-configuration | head -c 300
# expect JSON with "issuer": "https://auth.sevynid.com/"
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
docker compose ps                    # status of all 8 services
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

## Troubleshooting

| Symptom | First check |
|---|---|
| Nothing public answers | `docker compose logs cloudflared` — tunnel connected? Token right? |
| `id.sevynid.com` 502/blank | `docker compose ps` — zitadel-api/login healthy? `docker compose logs caddy` |
| Zitadel login loops / 500 | `docker compose logs zitadel-api` — first-instance setup finished? Masterkey 32 chars? |
| MAS login fails at Zitadel | Redirect URI exact match (`.../upstream/callback/01M8NT4NX1VQTRATQP5F0KYX5J`)? Client id/secret in `.env` + config re-rendered? |
| Synapse won't start | Signing key exists (7a)? MAS secret matches on both sides? Permission error on /data — config/key chown (render) + media-volume chown (7b)? `docker compose logs synapse` |
| Element X can't find the homeserver | `curl https://sevynid.com/.well-known/matrix/client` — Caddy serving it? DNS CNAMEs resolving (step 4d)? |
| Voice/video calls fail | `turn.sevynid.com` resolves to the box IP? UFW host port + relay range open (step 1)? `turn_allow_guests: false` is intended — guests can't use TURN |
| `docker compose` not found | Step 1 — the plugin binary, not apt's `docker-compose` 1.29.2 |
| Postgres init didn't run | `init.sh` runs only on the first boot of an empty volume — if the volume already exists, roles/DBs must be created by hand |

## Not in this runbook (separate work)

- Transactional-mail sender (open decision) — needed before signup
  opens, not before build. The first accounts are created by the admin
  with verified emails.
- `turns:` (TLS TURN) — needs a cert on coturn; follow-up.
- LiveKit + `lk-jwt-service` (Element Call voice/video) — calls step.
- MAS worker process — `server` only for v1.
- Backups — nightly Postgres dumps to R2 (provisioning step).
- Hardening + backup-restore drill before any real user is invited.
