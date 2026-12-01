#!/usr/bin/env python3
"""SevynOS ID — render runtime configs from .env + generated secrets.

Usage (on the box, from the repo root):
    cp .env.example .env        # first time only; fill in ZITADEL_ADMIN_PASSWORD
    ./scripts/render-configs.py # generates missing secrets, renders configs

What it does:
  1. Reads .env (KEY=VALUE). Missing secrets are GENERATED and appended to
     .env (never printed): Postgres passwords, Zitadel masterkey, login
     cookie secret, MAS encryption key, MAS/Synapse shared secrets, TURN
     secret. All generated values are alphanumeric (or hex/base64 without
     shell-special characters) except the admin password, which includes
     symbols for Zitadel's complexity policy.
  2. Generates MAS signing keys once (openssl) under secrets/mas/*.pem.
  3. Renders config/mas/config.yaml, config/synapse/homeserver.yaml,
     config/coturn/turnserver.conf and config/stalwart/bootstrap.json
     from their *.template files, then chowns the service-owned ones
     (MAS runs as UID 65532, Synapse as UID 991 — a 600 root-owned
     rendered config is unreadable by the service). The Stalwart
     bootstrap file is the exception: it is submitted to the server's
     JMAP API at deploy time (runbook §10), not mounted into the
     container, so it needs no chown — and Stalwart 1.x has no
     config.toml at all (its config lives in its data store; the
     bootstrap only writes /etc/stalwart/config.json, which holds the
     data-store settings). Do NOT add a config.toml for Stalwart.
  4. Verifies no placeholder remains in any rendered file. Fails loudly
     otherwise. Never prints a secret value — only key names and whether
     each was generated or kept.

What it does NOT do (deliberate):
  - MAS_ZITADEL_CLIENT_ID / MAS_ZITADEL_CLIENT_SECRET are NOT generated.
    They come from the OIDC client registered in Zitadel (runbook step 5).
    If they are missing, the MAS config is skipped with a clear message and
    the other two configs still render.
  - CLOUDFLARED_TUNNEL_TOKEN is NOT generated. It comes from the Cloudflare
    API at tunnel creation (runbook step 4). cloudflared will not start
    without it; everything else still renders.
  - Nothing here is ever committed: .env, rendered configs and secrets/ are
    git-ignored. The repo holds templates only.

Re-running is safe: existing secrets are kept, missing ones are generated,
configs are re-rendered. To rotate a secret, delete its line from .env (and
its PEM file for MAS keys) and re-run — then restart the affected service.
"""
import os
import re
import secrets
import string
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")
SECRETS_DIR = os.path.join(ROOT, "secrets", "mas")

# (env key, generator) — generated only when missing or empty.
ALNUM = string.ascii_letters + string.digits


def rand_alnum(n):
    return "".join(secrets.choice(ALNUM) for _ in range(n))


def rand_hex(nbytes):
    return secrets.token_hex(nbytes)


def admin_password():
    # Zitadel complexity: >=8 chars with upper, lower, digit, symbol.
    # Symbols avoid $, #, quotes, backslash (shell/.env hazards).
    parts = [
        "".join(secrets.choice(string.ascii_uppercase) for _ in range(4)),
        "".join(secrets.choice(string.ascii_lowercase) for _ in range(4)),
        "".join(secrets.choice(string.digits) for _ in range(4)),
        "".join(secrets.choice("!@%^&*") for _ in range(2)),
    ]
    chars = list("".join(parts))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


GENERATORS = {
    "POSTGRES_PASSWORD": lambda: rand_alnum(32),
    "POSTGRES_ZITADEL_PASSWORD": lambda: rand_alnum(32),
    "POSTGRES_MAS_PASSWORD": lambda: rand_alnum(32),
    "POSTGRES_SYNAPSE_PASSWORD": lambda: rand_alnum(32),
    "ZITADEL_MASTERKEY": lambda: rand_alnum(32),  # exactly 32 chars
    "LOGIN_SESSION_COOKIE_SECRET": lambda: secrets.token_urlsafe(32),
    "ZITADEL_ADMIN_PASSWORD": admin_password,
    "MAS_ENCRYPTION_KEY": lambda: rand_hex(32),  # 64 hex chars = 32 bytes
    "MAS_MATRIX_SECRET": lambda: rand_alnum(48),
    "SYNAPSE_REGISTRATION_SHARED_SECRET": lambda: rand_alnum(48),
    "SYNAPSE_MACAROON_SECRET_KEY": lambda: rand_alnum(48),
    "SYNAPSE_FORM_SECRET": lambda: rand_alnum(48),
    "TURN_STATIC_AUTH_SECRET": lambda: rand_alnum(48),
}

# Rendered files the services must own to read: MAS runs as UID 65532 and
# Synapse as UID 991 (see docker-compose.yml). A 600 root-owned config is
# unreadable by the service — both failed with EACCES on the 2026-11-30
# deploy until the box chowned them by hand. Chown is best-effort: a
# non-root render (sandbox, fresh checkout) warns and continues.
FILE_OWNERS = {
    "config/mas/config.yaml": 65532,
    "config/synapse/homeserver.yaml": 991,
}
SYNAPSE_UID = 991

# (template, output, required env keys) — required keys must be non-empty.
# The Stalwart bootstrap needs no env keys: the hostname/domain are fixed
# for this repo (mx.sevynid.com / sevynid.com) and the rest are the
# minimal-boot choices documented in docs/runbook.md §10.
TEMPLATES = [
    ("config/mas/config.yaml.template", "config/mas/config.yaml",
     ["MAS_ZITADEL_CLIENT_ID", "MAS_ZITADEL_CLIENT_SECRET"]),
    ("config/synapse/homeserver.yaml.template", "config/synapse/homeserver.yaml", []),
    ("config/coturn/turnserver.conf.template", "config/coturn/turnserver.conf", []),
    ("config/stalwart/bootstrap.json.template", "config/stalwart/bootstrap.json", []),
]

# Fixed defaults for non-secret settings: filled in when missing or empty
# (unlike GENERATORS, these are not random — they are the standard ports).
# The dev box overrides them (3479 + 61000-61199): Headscale's embedded
# DERP owns host UDP 3478, and the full relay range collides with the
# box's ephemeral port range. The templates + docker-compose.yml read
# these vars, so a re-render after this lands must NOT reset them.
DEFAULTS = {
    "COTURN_HOST_PORT": "3478",
    "COTURN_RELAY_MIN_PORT": "49152",
    "COTURN_RELAY_MAX_PORT": "65535",
}

MAS_KEYS = [
    ("__MAS_KEY_RSA__", "rsa.pem", ["genrsa", "-traditional", "2048"]),
    ("__MAS_KEY_EC_P256__", "ec-p256.pem", ["ecparam", "-name", "prime256v1", "-genkey", "-noout"]),
    ("__MAS_KEY_EC_P384__", "ec-p384.pem", ["ecparam", "-name", "secp384r1", "-genkey", "-noout"]),
    ("__MAS_KEY_EC_SECP256K1__", "ec-secp256k1.pem", ["ecparam", "-name", "secp256k1", "-genkey", "-noout"]),
]


def read_env(path):
    env = {}
    order = []
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                    order.append(line)
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip("\"").strip("'")
                env[key] = value
                order.append(line)
    return env, order


def write_env(path, env, order):
    seen = set()
    lines = []
    for line in order:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.partition("=")[0].strip()
            if key in env and key not in seen:
                lines.append(f"{key}={env[key]}")
                seen.add(key)
        else:
            lines.append(line)  # keep comments and blank lines
    for key, value in env.items():
        if key not in seen:
            lines.append(f"{key}={value}")
            seen.add(key)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def ensure_mas_keys():
    os.makedirs(SECRETS_DIR, mode=0o700, exist_ok=True)
    pems = {}
    for placeholder, filename, cmd in MAS_KEYS:
        path = os.path.join(SECRETS_DIR, filename)
        if os.path.exists(path):
            print(f"  MAS key {filename}: kept")
        else:
            print(f"  MAS key {filename}: generating (openssl {' '.join(cmd)})")
            with open(path, "w") as f:
                subprocess.run(["openssl"] + cmd, stdout=f, check=True)
            os.chmod(path, 0o600)
        with open(path) as f:
            pems[placeholder] = f.read().rstrip("\n")
    return pems


def render(template_path, output_path, env, pems):
    with open(template_path) as f:
        text = f.read()
    lines = text.splitlines()

    def is_comment(line):
        # YAML / coturn `# ...` lines are documentation, not config: the
        # templates describe their own placeholder syntax as literal
        # ${VAR} (and __MAS_KEY_*__) in their header comments. Those must
        # never count as missing placeholders or leftovers.
        return line.lstrip().startswith("#")

    missing = []
    for line in lines:
        if is_comment(line):
            continue
        for key in re.findall(r"\$\{([A-Za-z0-9_]+)\}", line):
            if key not in env or env[key] == "":
                missing.append(key)
    if missing:
        print(f"  SKIP {output_path}: missing env values: {', '.join(sorted(set(missing)))}")
        return False
    out_lines = []
    for line in lines:
        if is_comment(line):
            out_lines.append(line)
            continue
        stripped = line.strip()
        if stripped in pems:
            indent = line[: len(line) - len(line.lstrip())]
            for pem_line in pems[stripped].splitlines():
                out_lines.append(indent + pem_line)
        else:
            out_lines.append(re.sub(
                r"\$\{([A-Za-z0-9_]+)\}",
                lambda m: env[m.group(1)], line))
    rendered = "\n".join(out_lines) + "\n"
    leftover = []
    for line in out_lines:
        if is_comment(line):
            continue
        leftover += re.findall(r"\$\{[A-Za-z0-9_]+\}|__MAS_KEY_[A-Z0-9_]+__", line)
    if leftover:
        print(f"  FAIL {output_path}: placeholders remain: {sorted(set(leftover))}")
        sys.exit(1)
    with open(output_path, "w") as f:
        f.write(rendered)
    os.chmod(output_path, 0o600)
    # Service-file ownership (see FILE_OWNERS): the container runs as a
    # non-root UID, so the rendered config must be owned by that UID.
    rel = os.path.relpath(output_path, ROOT)
    if rel in FILE_OWNERS:
        try:
            os.chown(output_path, FILE_OWNERS[rel], -1)
        except OSError as exc:
            print(f"  WARNING: could not chown {output_path} to "
                  f"{FILE_OWNERS[rel]}: {exc}")
    print(f"  rendered {output_path}")
    return True


def main():
    if not os.path.exists(ENV_PATH):
        print(f"ERROR: {ENV_PATH} not found — copy .env.example to .env first.")
        sys.exit(1)
    env, order = read_env(ENV_PATH)
    print("Secrets:")
    changed = False
    for key, gen in GENERATORS.items():
        if key not in env or env[key] == "":
            env[key] = gen()
            changed = True
            print(f"  {key}: generated")
        else:
            print(f"  {key}: kept")
    for key, value in DEFAULTS.items():
        if key not in env or env[key] == "":
            env[key] = value
            changed = True
            print(f"  {key}: default {value}")
        else:
            print(f"  {key}: kept ({env[key]})")
    # ZITADEL_MASTERKEY must be exactly 32 chars (Zitadel refuses anything else).
    if len(env.get("ZITADEL_MASTERKEY", "")) != 32:
        print("ERROR: ZITADEL_MASTERKEY must be exactly 32 characters.")
        sys.exit(1)
    if changed:
        write_env(ENV_PATH, env, order)
        print(f"  wrote {ENV_PATH} (mode 600)")
    print("MAS signing keys:")
    pems = ensure_mas_keys()
    print("Rendering configs:")
    rendered_any = False
    for template, output, required in TEMPLATES:
        missing_req = [k for k in required if k not in env or env[k] == ""]
        if missing_req:
            print(f"  SKIP config/{os.path.basename(output)}: set in .env first: "
                  f"{', '.join(missing_req)} (runbook step 5: register the MAS "
                  f"OIDC client in Zitadel, then re-run this script)")
            continue
        if render(os.path.join(ROOT, template), os.path.join(ROOT, output), env, pems):
            rendered_any = True
    # Synapse's signing key is generated by runbook 7a (not by render),
    # but it is also read by UID 991 at start — chown it too when present.
    synapse_dir = os.path.join(ROOT, "config", "synapse")
    if os.path.isdir(synapse_dir):
        for name in os.listdir(synapse_dir):
            if name.endswith(".signing.key"):
                key_path = os.path.join(synapse_dir, name)
                try:
                    os.chown(key_path, SYNAPSE_UID, -1)
                except OSError as exc:
                    print(f"  WARNING: could not chown {key_path} to "
                          f"{SYNAPSE_UID}: {exc}")
    if not rendered_any:
        print("NOTE: no configs rendered (see SKIP lines above).")
    print("Done. Never commit .env, rendered configs, or secrets/.")


if __name__ == "__main__":
    main()
