# MatrixRTC calls backend (Element Call / LiveKit)

Element X needs this backend to start a call. TURN alone cannot do it — since
early 2025 Element X requires the Element Call (MatrixRTC/LiveKit) backend, and
without it calls fail with `MISSING_MATRIX_RTC_TRANSPORT`.

## What this PR adds (repo files)

- `docker-compose.yml`: `livekit` (SFU, `livekit/livekit-server:v1.13.10`) and
  `lk-jwt-service` (MatrixRTC Authorization Service,
  `ghcr.io/element-hq/lk-jwt-service:0.9.0`) on the `sevynid` network.
  LiveKit publishes 7881/tcp (ICE over TCP) and UDP 40000-40999 (media) on the
  host; 7880 and lk-jwt-service's 8080 stay internal (Caddy reaches them by
  container name). The LiveKit secret is a Compose secret fed from
  `LIVEKIT_SECRET` in `/opt/sevyn-id/.env`.
- `config/livekit/livekit.yaml.example`: the LiveKit config template. The real
  `livekit.yaml` is written from it at deploy and is NEVER in git (it holds
  the secret).
- `config/caddy/Caddyfile`: `@rtc` host `matrix-rtc.sevynid.com` with
  `handle_path /livekit/jwt/*` -> `lk-jwt-service:8080` and
  `handle_path /livekit/sfu/*` -> `livekit:7880`, plus the legacy
  `org.matrix.msc4143.rtc_foci` key in the apex `/.well-known/matrix/client`
  response (fallback for older clients; Element Call 0.24+ reads the Synapse
  transports endpoint instead).

## What is NOT in this PR (box-local, applied at deploy)

`config/synapse/homeserver.yaml` is not in git (it holds secrets and the
signing key). Add this block at deploy, replacing the `TODO (calls step)`
comment:

```yaml
experimental_features:
  msc4143_enabled: true   # serves matrix_rtc to clients (the rtc/transports endpoint)
  msc4222_enabled: true   # state_after in /sync, used to track room state
# Delayed events (MSC4140). Without them, calls get stuck with ghost participants.
max_event_delay_duration: 24h
# Raised from the defaults (0.2/s, burst 10) for bursty call key sharing
rc_message:
  per_second: 0.5
  burst_count: 30
# Call membership heartbeats restart a delayed event about every 5 seconds
rc_delayed_event_mgmt:
  per_second: 1
  burst_count: 20
matrix_rtc:
  transports:
    - type: livekit
      livekit_service_url: https://matrix-rtc.sevynid.com/livekit/jwt
```

Notes: `msc3266_enabled` is no longer needed (room summary API is stable since
Synapse 1.153). Keep `livekit_service_url` — Element Call 0.28 and Element Web
1.12.32 still use it; the `url` field is only for app-service mode, which we do
not use (direct mode: clients call lk-jwt-service themselves).

## Deploy (on the box, after this PR merges)

1. `git fetch origin main`, check out the compose + Caddy + livekit template
   files only. Never check out the repo Caddyfile over the box one — hand-merge
   the `@rtc` block and the `rtc_foci` line into the box Caddyfile, keeping its
   box-local handles.
2. Generate the secret (once, never in shell history, never printed):
   `umask 077; openssl rand -hex 32` -> append `LIVEKIT_SECRET=<value>` to
   `/opt/sevyn-id/.env` (0600). Write the real `config/livekit/livekit.yaml`
   (0600) from the example with that value.
3. Edit the box `homeserver.yaml`: add the block above (replace the TODO).
4. DNS + tunnel: `matrix-rtc.sevynid.com` CNAME -> tunnel, tunnel ingress rule
   -> `http://caddy:8080` (system Cloudflare connector). Media ports bypass the
   tunnel (direct to the box, like coturn).
5. Firewall: `ufw allow 7881/tcp` and `ufw allow 40000:40999/udp`. The media
   range sits below coturn's published 49152-65535/udp — Docker refuses
   overlapping host UDP mappings, so the docs' 50000-60000 default fails to
   bind; and never use `${VAR:-default}` in a port range (this Compose
   version resolves the host port to 0).
6. `docker compose config --quiet`, then
   `docker compose up -d livekit lk-jwt-service` and restart caddy + synapse.

## Proof (owed before calling it done)

1. `https://matrix-rtc.sevynid.com/livekit/jwt/healthz` -> 200.
2. `https://matrix-rtc.sevynid.com/livekit/sfu/` -> `OK`.
3. Transports endpoint returns the livekit transport (any local user's token):
   `GET https://matrix.sevynid.com/_matrix/client/unstable/org.matrix.msc4143/rtc/transports`
   — expect `{"rtc_transports":[{"type":"livekit","livekit_service_url":"https://matrix-rtc.sevynid.com/livekit/jwt"}]}`.
   Empty `{}` = `matrix_rtc` missing; 404 = `msc4143_enabled` off.
4. lk-jwt-service log shows token requests on a real call.
5. REAL CALL: Kevon <-> Yasana on Element X, video + voice (the exact failing case).
6. TURN Allocate test (separately owed) for NAT traversal.
7. lk-jwt-service must reach the homeserver federation API to check OpenID
   tokens — verify from the container at deploy
   (`https://matrix.sevynid.com/_matrix/federation/v1/version`).

## Security notes

- The LiveKit secret mints tokens for any room and calls the LiveKit server API.
  Never in git, never in shell history, never printed. 0600 everywhere.
- `LIVEKIT_FULL_ACCESS_HOMESERVERS=sevynid.com` only: other homeservers' users
  can join/receive but not publish or create rooms on our SFU.
- `room.auto_create: false` is load-bearing: without it LiveKit creates a room
  for any token holder.
- If `use_external_ip` gets the IP wrong, set `rtc.node_ip: 45.77.162.169` instead.
- No Element Call web app is hosted (not needed — Element X embeds it).
- No LiveKit built-in TURN (coturn already covers legacy; 7881 covers
  restrictive networks).
