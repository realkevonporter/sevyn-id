#!/usr/bin/env python3
"""Sevyn ID login API — custom login page backend.

Serves the custom login page (web/login/): handle/email + password
sign-in against Zitadel's Sessions API, plus completing an OIDC auth
request (the SevynOS onboarding flow) via OIDCService.CreateCallback.
Same origin (sevynid.com/api/login/* via Caddy). Stdlib only.

Runs as the `login-api` container on the sevynid network (box-local
service, defined in docker-compose.override.yml next to zitadel-hooks
and signup-api). The Zitadel admin PAT lives server-side only
(ZITADEL_PAT_FILE, mode 600) — the browser never sees it, and never
talks to Zitadel directly.

Endpoints:
  GET  /health                        -> {"ok": true}
  GET  /api/login/auth-request?authRequest=
                                      -> {"clientId","redirectUri",
                                          "loginHint","prompt"} or a
                                          clear expired/unavailable error
  POST /api/login                     -> create a session (user +
                                         password checks in one call);
                                         with authRequest, finalise it
                                         and return {"callbackUrl"};
                                         without, set the HttpOnly
                                         session cookie and return
                                         {"displayName","loginName"}
  POST /api/login/logout              -> terminate the session from
                                         the cookie, clear the cookie

Design: ~/workspace/sevyn-id-mail/work/sevyn-id-webapp/DESIGN.md.
The auth-request permission question (admin PAT vs a dedicated
login-client service user for GetAuthRequest / CreateCallback) is
open until proven live — see DESIGN.md section 3.

Rate limits (per client IP, fixed windows): login 10/min per IP and
5/10min per login name, auth-request 30/min, logout 30/min.
A wrong password and an unknown handle return the SAME generic error
— the page must never reveal whether a handle exists.

No secret, password, or session token is ever printed or logged.
"""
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

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("login-api")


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
ORG_ID = "401866566678937603"  # SevynOS org (record only).

HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AUTH_REQUEST_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
SESSION_ID_RE = re.compile(r"^\d+$")

# scope -> (window seconds, max requests)
LIMITS = {
    "login": (60, 10),
    "login-name": (600, 5),
    "auth-request": (60, 30),
    "logout": (60, 30),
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


def zitadel(method, path, body=None, timeout=30):
    """Call the Zitadel v2 API with the admin PAT. Returns (status, dict).
    Status 0 means the API was unreachable. Timeout is 30 s: Zitadel
    delays failed-password responses up to 10 s by default."""
    req = urllib.request.Request(ZITADEL_BASE + path, method=method)
    req.add_header("Host", ZITADEL_HOST)
    req.add_header("Authorization", "Bearer " + (ZITADEL_PAT or ""))
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    if ORG_ID:
        req.add_header("x-zitadel-orgid", ORG_ID)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"message": "Zitadel error %d" % e.code}
    except Exception as e:  # noqa: BLE001 - unreachable API
        log.error("zitadel %s %s failed: %s", method, path, e)
        return 0, {"message": "identity service unreachable"}


GENERIC_ERROR = "Incorrect handle or password."


def normalize_login_name(raw):
    """Accept a bare handle (cto) or a full login name
    (cto@sevynid.com, you@example.com). Returns the login name, or
    None when the input is neither a handle nor an email."""
    value = (raw or "").strip().lower()
    if not value:
        return None
    if "@" in value:
        return value if EMAIL_RE.match(value) else None
    if not HANDLE_RE.match(value):
        return None
    return value + "@sevynid.com"


def create_session(login_name, password):
    """One POST /v2/sessions call with the user check and the password
    check together (the API allows the password check in the same
    request as the user check). Returns (session_id, session_token)
    or (None, None) on any failure — callers show the generic error
    either way, so a failed password and an unknown handle are
    indistinguishable to the browser."""
    status, resp = zitadel("POST", "/v2/sessions", {
        "checks": {
            "user": {"loginName": login_name},
            "password": {"password": password},
        },
    })
    if status != 200:
        log.info("session create failed status=%d", status)
        return None, None
    session_id = resp.get("sessionId")
    session_token = resp.get("sessionToken")
    if not session_id or not session_token:
        log.warning("session create: no id/token in response")
        return None, None
    return session_id, session_token


def read_session_user(session_id):
    """Display name + login name for a fresh session (PAT read).
    Returns (display_name, login_name) or (None, None)."""
    status, resp = zitadel("GET", "/v2/sessions/%s" % session_id)
    if status != 200:
        log.warning("session read status=%d", status)
        return None, None
    user = ((resp.get("session") or {}).get("factors") or {}).get("user") or {}
    return user.get("displayName"), user.get("loginName")


def get_auth_request(auth_request_id):
    """GET /v2/oidc/auth_requests/{id}. Returns
    (info_dict, None) on success, (None, kind) on failure where kind
    is "expired" (404 — no such / finished request) or "unavailable"
    (anything else, incl. a permission problem — see DESIGN.md §3)."""
    status, resp = zitadel(
        "GET", "/v2/oidc/auth_requests/%s" % auth_request_id)
    if status == 200:
        ar = resp.get("authRequest") or {}
        return {
            "clientId": ar.get("clientId"),
            "redirectUri": ar.get("redirectUri"),
            "loginHint": ar.get("loginHint"),
            "prompt": ar.get("prompt") or [],
        }, None
    if status == 404:
        log.info("auth request %s: 404 (expired or unknown)",
                 auth_request_id)
        return None, "expired"
    log.warning("auth request %s: status=%d", auth_request_id, status)
    return None, "unavailable"


def complete_auth_request(auth_request_id, session_id, session_token):
    """POST /v2/oidc/auth_requests/{id} with the session — Zitadel
    returns the callback URL (redirect_uri + code + state). Returns
    (callback_url, None) or (None, kind) with kind as in
    get_auth_request."""
    status, resp = zitadel(
        "POST", "/v2/oidc/auth_requests/%s" % auth_request_id,
        {"session": {"sessionId": session_id,
                     "sessionToken": session_token}})
    if status == 200:
        url = resp.get("callbackUrl")
        if url:
            return url, None
        log.warning("auth request %s: no callbackUrl in response",
                    auth_request_id)
        return None, "unavailable"
    if status == 404:
        log.info("auth request %s: complete 404 (expired)",
                 auth_request_id)
        return None, "expired"
    log.warning("auth request %s: complete status=%d",
                auth_request_id, status)
    return None, "unavailable"


COOKIE_NAME = "sevynid_session"
COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 days; the Zitadel session itself
# expires server-side first if its own lifetime is shorter.


def session_cookie_value(session_id, session_token):
    # Session ids are digits, so splitting on the first "." is safe
    # whatever the token contains.
    return "%s.%s" % (session_id, session_token)


def parse_session_cookie(value):
    if not value or "." not in value:
        return None, None
    session_id, token = value.split(".", 1)
    if not SESSION_ID_RE.match(session_id) or not token:
        return None, None
    return session_id, token


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_json(self, status, obj, extra_headers=None):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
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

    def _session_cookie(self):
        cookies = self.headers.get("Cookie") or ""
        for part in cookies.split(";"):
            part = part.strip()
            if part.startswith(COOKIE_NAME + "="):
                return part[len(COOKIE_NAME) + 1:]
        return None

    def log_message(self, fmt, *args):
        pass  # handler logs carry the detail

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(200, {"ok": True})
            return
        if parsed.path == "/api/login/auth-request":
            ip = self._client_ip()
            limited, retry = rate_limited("auth-request", ip)
            if limited:
                self._send_json(429, {"error": "Too many checks — "
                                  "slow down a moment.",
                                  "retryAfter": retry})
                return
            auth_request_id = (
                parse_qs(parsed.query).get("authRequest", [""])[0] or ""
            ).strip()
            if not AUTH_REQUEST_RE.match(auth_request_id):
                self._send_json(404, {
                    "error": "expired",
                    "message": "This sign-in request has expired or is "
                               "no longer valid. Start sign-in again from "
                               "the app that sent you here."})
                return
            info, kind = get_auth_request(auth_request_id)
            if info is None:
                if kind == "expired":
                    self._send_json(404, {
                        "error": "expired",
                        "message": "This sign-in request has expired or "
                                   "is no longer valid. Start sign-in "
                                   "again from the app that sent you here."})
                else:
                    self._send_json(502, {
                        "error": "unavailable",
                        "message": "Couldn't load this sign-in request — "
                                   "try again in a moment."})
                return
            self._send_json(200, info)
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        body = self._read_json()
        if body is None:
            self._send_json(400, {"error": "bad json"})
            return
        if self.path == "/api/login":
            self._handle_login(body)
        elif self.path == "/api/login/logout":
            self._handle_logout()
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_login(self, body):
        ip = self._client_ip()
        limited, retry = rate_limited("login", ip)
        if limited:
            self._send_json(429, {"error": "Too many sign-in attempts "
                                  "from this address — try again later.",
                                  "retryAfter": retry})
            return
        login_name = normalize_login_name(body.get("loginName"))
        password = body.get("password")
        if (not login_name or not isinstance(password, str)
                or not password):
            self._send_json(400, {"error": "Enter your handle or email "
                                  "and your password."})
            return
        limited, retry = rate_limited("login-name", login_name)
        if limited:
            self._send_json(429, {"error": "Too many sign-in attempts "
                                  "for this account — try again later.",
                                  "retryAfter": retry})
            return
        auth_request_id = str(body.get("authRequest") or "").strip()
        if auth_request_id and not AUTH_REQUEST_RE.match(auth_request_id):
            self._send_json(404, {
                "error": "expired",
                "message": "This sign-in request has expired or is no "
                           "longer valid. Start sign-in again from the "
                           "app that sent you here."})
            return
        session_id, session_token = create_session(login_name, password)
        if not session_id:
            # Wrong password and unknown handle: same answer, by design.
            self._send_json(401, {"error": GENERIC_ERROR})
            return
        log.info("login ok session=%s authRequest=%s",
                 session_id, bool(auth_request_id))
        if auth_request_id:
            callback_url, kind = complete_auth_request(
                auth_request_id, session_id, session_token)
            if callback_url is None:
                if kind == "expired":
                    self._send_json(404, {
                        "error": "expired",
                        "message": "This sign-in request has expired or "
                                   "is no longer valid. Start sign-in "
                                   "again from the app that sent you here."})
                else:
                    self._send_json(502, {
                        "error": "Couldn't finish this sign-in — try "
                                 "again in a moment."})
                return
            self._send_json(200, {"ok": True, "callbackUrl": callback_url})
            return
        display_name, _ = read_session_user(session_id)
        cookie = ("%s=%s; HttpOnly; Secure; SameSite=Lax; Path=/; "
                  "Max-Age=%d" % (COOKIE_NAME,
                                  session_cookie_value(session_id,
                                                       session_token),
                                  COOKIE_MAX_AGE))
        self._send_json(200, {"ok": True, "displayName": display_name,
                              "loginName": login_name},
                        extra_headers={"Set-Cookie": cookie})

    def _handle_logout(self):
        ip = self._client_ip()
        limited, retry = rate_limited("logout", ip)
        if limited:
            self._send_json(429, {"error": "Too many requests — try again "
                                  "in a moment.",
                                  "retryAfter": retry})
            return
        session_id, session_token = parse_session_cookie(
            self._session_cookie())
        clear = ("%s=; HttpOnly; Secure; SameSite=Lax; Path=/; "
                 "Max-Age=0" % COOKIE_NAME)
        if session_id:
            status, _ = zitadel("DELETE", "/v2/sessions/%s" % session_id,
                                {"sessionToken": session_token})
            log.info("logout session=%s status=%d", session_id, status)
        self._send_json(200, {"ok": True},
                        extra_headers={"Set-Cookie": clear})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    if not ZITADEL_PAT:
        log.error("no Zitadel PAT — set ZITADEL_PAT_FILE")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log.info("login-api listening on :%d", port)
    server.serve_forever()
