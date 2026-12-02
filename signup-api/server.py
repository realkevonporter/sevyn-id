#!/usr/bin/env python3
"""Sevyn ID signup API — handle picker backend.

Serves the custom signup page (web/signup/): real-time handle
availability + account creation + email verification, all behind the
same origin (sevynid.com/api/* via Caddy). Stdlib only.

Runs as the `signup-api` container on the sevynid network (box-local
service, defined in docker-compose.override.yml next to zitadel-hooks).
The Zitadel admin PAT lives server-side only (ZITADEL_PAT_FILE, mode
600) — the browser never sees it, and never talks to Zitadel directly.

Endpoints:
  GET  /health                     -> {"ok": true}
  GET  /api/availability?handle=   -> {"available", "reason", "message"}
  POST /api/signup                 -> create user + send verify code
  POST /api/signup/verify          -> verify the emailed code
  POST /api/signup/resend          -> re-send the code

Availability mirrors the handle guard's rules (server.py — the guard
stays the final enforcer at creation and arbitrates the race where two
people grab the same handle): lowercase, charset, the exact-match
RESERVED set, then a Zitadel ListUsers UserNameQuery (EQUALS the bare
handle, plus STARTS_WITH "<handle>@" to catch email-usernames from the
stock Login V2 flow, whose local part is the handle). Returns only
available/taken + a short reason — no user detail.

Rate limits (per client IP, fixed windows): availability 30/min,
signup 5/hour, verify 10/10min per user, resend 5/hour per user.
A public availability endpoint must not let anyone enumerate handles
freely; the guard + Zitadel remain the real enforcement.

No secret, password, or verification code is ever printed or logged.
"""
import importlib.util
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The guard's RESERVED set, imported live when the hooks file is
# mounted (HOOKS_SERVER_PATH) so the pre-check can never drift from
# the enforcer; the embedded copy below is the fallback for local dev.
# The guard remains the final enforcer at creation either way — a stale
# copy here can only make the pre-check wrong, never the outcome.
_RESERVED_FALLBACK = {
    "realkevonporter", "kevon", "kevonporter", "shevonfacey",
    "tajayedwards", "kendrasmith", "sevyn", "sevynid", "sevynporter",
    "realsevynporter", "ashiasmith", "shaniceflemmings",
    "support", "admin", "mail", "privacy", "contact", "chat", "help",
    "tokrah", "official", "sevynos",
}


def _load_reserved():
    path = os.environ.get("HOOKS_SERVER_PATH", "/hooks/server.py")
    try:
        spec = importlib.util.spec_from_file_location(
            "sevyn_hooks_server", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if isinstance(getattr(mod, "RESERVED", None), (set, frozenset)):
            return set(mod.RESERVED), "guard"
    except Exception as e:  # noqa: BLE001 - fallback is the point
        print("reserved set: guard import failed (%s), using embedded" % e,
              file=sys.stderr)
    return set(_RESERVED_FALLBACK), "embedded"


RESERVED, RESERVED_SOURCE = _load_reserved()

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("signup-api")
log.info("reserved set: %d words from %s", len(RESERVED), RESERVED_SOURCE)


def read_secret_file(path, what):
    if not path:
        return None
    try:
        with open(path) as f:
            v = f.read().strip()
        if not v:
            log.error("%s file %s is empty", what, path)
            return None
        return v
    except OSError as e:
        log.error("cannot read %s file %s: %s", what, path, e)
        return None


ZITADEL_PAT = read_secret_file(os.environ.get("ZITADEL_PAT_FILE"),
                               "zitadel admin PAT")
ZITADEL_BASE = os.environ.get("ZITADEL_BASE", "http://zitadel-api:8080")
ZITADEL_HOST = os.environ.get("ZITADEL_HOST", "auth.sevynid.com")
ORG_ID = "401866566678937603"  # SevynOS org (record only; creation
# follows the PAT's org context, as the proven signup scripts do).

HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERID_RE = re.compile(r"^\d+$")
CODE_RE = re.compile(r"^[A-Za-z0-9]{6}$")

# scope -> (window seconds, max requests)
LIMITS = {
    "availability": (60, 30),
    "signup": (3600, 5),
    "verify": (600, 10),
    "resend": (3600, 5),
}
_buckets = {}
_buckets_lock = threading.Lock()


def rate_limited(scope, key):
    """Fixed-window counter. Returns (limited, retry_after_seconds)."""
    window, maximum = LIMITS[scope]
    now = time.time()
    with _buckets_lock:
        start, count = _buckets.get((scope, key), (now, 0))
        if now - start >= window:
            start, count = now, 0
        count += 1
        _buckets[(scope, key)] = (start, count)
        if count > maximum:
            return True, int(window - (now - start)) + 1
        return False, 0


def zitadel(method, path, body=None):
    """Call the Zitadel v2 API with the admin PAT. Returns (status, dict).
    Status 0 means the API was unreachable."""
    req = urllib.request.Request(ZITADEL_BASE + path, method=method)
    req.add_header("Host", ZITADEL_HOST)
    req.add_header("Authorization", "Bearer " + (ZITADEL_PAT or ""))
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"message": "Zitadel error %d" % e.code}
    except Exception as e:  # noqa: BLE001 - unreachable API
        log.error("zitadel %s %s failed: %s", method, path, e)
        return 0, {"message": "identity service unreachable"}


def check_handle_local(handle):
    """The guard's rules, minus the Zitadel lookup. Returns
    (allowed, reason, message). reason: reserved|invalid|None."""
    if not handle:
        return False, "invalid", "Type a handle."
    if not HANDLE_RE.match(handle):
        return False, "invalid", (
            "Handles use lowercase letters, numbers, dots, underscores "
            "and dashes, and start with a letter or number.")
    if handle in RESERVED:
        return False, "reserved", "That handle is reserved."
    return True, None, ""


def check_availability(handle):
    """Full availability: local rules, then the Zitadel lookup.
    Returns (available, reason, message)."""
    ok, reason, message = check_handle_local(handle)
    if not ok:
        return False, reason, message
    # Bare username, exact match.
    status, resp = zitadel("POST", "/v2/users", {"queries": [
        {"userNameQuery": {"userName": handle,
                           "method": "TEXT_QUERY_METHOD_EQUALS"}},
    ]})
    if status == 0:
        return False, "invalid", (
            "Couldn't check that handle right now — try again in a moment.")
    total = (resp.get("details") or {}).get("totalResult", 0)
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = 0
    if total > 0:
        return False, "taken", "That handle is already taken."
    # Email-username from the stock Login V2 flow ("handle@..."): its
    # local part IS the handle, so it collides too.
    status, resp = zitadel("POST", "/v2/users", {"queries": [
        {"userNameQuery": {"userName": handle + "@",
                           "method": "TEXT_QUERY_METHOD_STARTS_WITH"}},
    ]})
    if status == 0:
        return False, "invalid", (
            "Couldn't check that handle right now — try again in a moment.")
    total = (resp.get("details") or {}).get("totalResult", 0)
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = 0
    if total > 0:
        return False, "taken", "That handle is already taken."
    return True, None, "Available."


def _zitadel_message(resp, default):
    msg = resp.get("message") if isinstance(resp, dict) else None
    if isinstance(msg, str) and msg.strip():
        return msg.strip()
    return default


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode())
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def _client_ip(self):
        fwd = self.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[0].strip()
        return self.client_address[0]

    def log_message(self, fmt, *args):
        pass  # handler logs carry the detail

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(200, {"ok": True})
            return
        if parsed.path == "/api/availability":
            ip = self._client_ip()
            limited, retry = rate_limited("availability", ip)
            if limited:
                self._send_json(429, {"error": "Too many checks — "
                                  "slow down a moment.",
                                  "retryAfter": retry})
                return
            handle = (parse_qs(parsed.query).get("handle", [""])[0]
                      or "").strip().lower()
            available, reason, message = check_availability(handle)
            log.info("availability handle=%r available=%s reason=%s",
                     handle, available, reason)
            self._send_json(200, {"available": available,
                                  "reason": reason, "message": message})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        body = self._read_json()
        if body is None:
            self._send_json(400, {"error": "bad json"})
            return
        if self.path == "/api/signup":
            self._handle_signup(body)
        elif self.path == "/api/signup/verify":
            self._handle_verify(body)
        elif self.path == "/api/signup/resend":
            self._handle_resend(body)
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_signup(self, body):
        ip = self._client_ip()
        limited, retry = rate_limited("signup", ip)
        if limited:
            self._send_json(429, {"error": "Too many signups from this "
                              "address — try again later.",
                              "retryAfter": retry})
            return
        handle = str(body.get("handle") or "").strip().lower()
        first = str(body.get("firstName") or "").strip()
        last = str(body.get("lastName") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        password = body.get("password") or ""
        ok, reason, message = check_handle_local(handle)
        if not ok:
            self._send_json(400, {"error": message, "reason": reason})
            return
        if not first or len(first) > 100 or not last or len(last) > 100:
            self._send_json(400, {"error": "Enter your first and last name."})
            return
        if not EMAIL_RE.match(email):
            self._send_json(400, {"error": "Enter a valid email address."})
            return
        domain = email.rsplit("@", 1)[-1].lower()
        if domain == "sevynid.com" or domain.endswith(".sevynid.com"):
            # Same trap rule as the guard: the code would go to a Sevyn
            # inbox that cannot receive mail until verified.
            self._send_json(400, {
                "error": "Use an email you can already open — your "
                         "verification code goes there, and a Sevyn inbox "
                         "can't receive mail until your email is verified."})
            return
        if (not isinstance(password, str) or len(password) < 8
                or not re.search(r"[a-z]", password)
                or not re.search(r"[A-Z]", password)
                or not re.search(r"[0-9]", password)
                or not re.search(r"[^A-Za-z0-9]", password)):
            self._send_json(400, {"error": "Your password needs at least "
                              "8 characters, with upper and lowercase "
                              "letters, a number, and a symbol."})
            return
        # The guard (server.py) runs on this call as the final enforcer:
        # its forwarded 400 carries the plain-language reason, which we
        # pass straight through instead of a generic error.
        status, resp = zitadel("POST", "/v2/users/human", {
            "username": handle,
            "profile": {"givenName": first, "familyName": last,
                        "displayName": "%s %s" % (first, last)},
            "email": {"email": email},
            "password": {"password": password, "changeRequired": False},
        })
        if status != 200:
            msg = _zitadel_message(
                resp, "Could not create your Sevyn ID — please try again.")
            log.info("signup handle=%r failed status=%d", handle, status)
            self._send_json(400 if 400 <= status < 500 else 502,
                            {"error": msg})
            return
        user_id = resp.get("userId")
        if not user_id:
            log.warning("signup handle=%r: no userId in response", handle)
            self._send_json(502, {"error": "Could not create your Sevyn ID "
                                  "— please try again."})
            return
        log.info("signup handle=%r created userId=%s", handle, user_id)
        status, _ = zitadel("POST", "/v2/users/%s/email/send" % user_id,
                            {"sendCode": {}})
        code_sent = status == 200
        if not code_sent:
            log.warning("signup userId=%s: code send status=%d",
                        user_id, status)
        self._send_json(201, {"userId": user_id, "codeSent": code_sent})

    def _handle_verify(self, body):
        user_id = str(body.get("userId") or "").strip()
        code = str(body.get("code") or "").strip()
        if not USERID_RE.match(user_id) or not CODE_RE.match(code):
            self._send_json(400, {"error": "Enter the 6-character code "
                                  "from your email."})
            return
        ip = self._client_ip()
        limited, retry = rate_limited("verify", ip + ":" + user_id)
        if limited:
            self._send_json(429, {"error": "Too many attempts — try again "
                                  "in a few minutes.",
                                  "retryAfter": retry})
            return
        status, resp = zitadel(
            "POST", "/v2/users/%s/email/verify" % user_id,
            {"verificationCode": code})
        if status != 200:
            log.info("verify userId=%s failed status=%d", user_id, status)
            self._send_json(400, {"error": "That code didn't match. "
                                  "Check the code in your email and try "
                                  "again."})
            return
        log.info("verify userId=%s ok", user_id)
        self._send_json(200, {"ok": True})

    def _handle_resend(self, body):
        user_id = str(body.get("userId") or "").strip()
        if not USERID_RE.match(user_id):
            self._send_json(400, {"error": "bad request"})
            return
        limited, retry = rate_limited("resend", user_id)
        if limited:
            self._send_json(429, {"error": "Too many resends — try again "
                                  "in a bit.",
                                  "retryAfter": retry})
            return
        status, _ = zitadel("POST", "/v2/users/%s/email/send" % user_id,
                            {"sendCode": {}})
        if status != 200:
            log.warning("resend userId=%s status=%d", user_id, status)
            self._send_json(502, {"error": "Couldn't send the code — "
                                  "try again in a moment."})
            return
        self._send_json(200, {"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    if not ZITADEL_PAT:
        log.error("no Zitadel PAT — set ZITADEL_PAT_FILE")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log.info("signup-api listening on :%d", port)
    server.serve_forever()
