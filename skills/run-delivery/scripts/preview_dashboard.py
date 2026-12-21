"""Private, read-only rehearsal over one loopback origin. No published view imports this service."""

from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import secrets
import select
import socketserver
import sys
import threading
import time


ASSETS = Path(__file__).resolve().parents[2] / "delivery-views/assets"
CHALLENGE_SECONDS = 90
SESSION_SECONDS = 300
DENIED = (403, {"status": "denied"})
UNAVAILABLE = (503, {"status": "unavailable"})
STALE = (409, {"status": "stale"})


def assets():
    # Only the existing theme tokens and controller are shared. Never load an external font, record or live endpoint.
    tokens, marker, _ = (ASSETS / "line-map.css").read_bytes().partition(b".theme-switch {")
    if not marker or b"@import" in tokens or b"url(" in tokens:
        raise ValueError("dashboard: unavailable theme")
    return {"/": ("text/html", (ASSETS / "preview.html").read_bytes()),
            "/tokens.css": ("text/css", tokens),
            "/preview.css": ("text/css", (ASSETS / "preview.css").read_bytes()),
            "/page.js": ("text/javascript", (ASSETS / "page.js").read_bytes()),
            "/preview.js": ("text/javascript", (ASSETS / "preview.js").read_bytes())}


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        # Request lines, even malformed ones, can contain private text.
        pass

    def send_error(self, code, *args, **kwargs):
        self.answer(*DENIED)

    def start_reply(self, status, kind, length=None):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def answer(self, status, body, kind="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body, allow_nan=False).encode()
        self.start_reply(status, kind, len(raw))
        if self.command != "HEAD":
            self.wfile.write(raw)

    def pair(self):
        # Both messages go down this one response. The code can never be exchanged for access.
        code, request = self.server.begin()
        if not request:
            return self.answer(*UNAVAILABLE)
        try:
            self.start_reply(200, "application/x-ndjson")
            self.write_record({"code": code})
            while not request["answer"].wait(.5):
                if select.select([self.connection], [], [], 0)[0]:
                    return  # The reader left. Do not retain a request for a different tab.
                if self.server.clock() >= request["until"]:
                    return self.write_record(DENIED[1])
            try:
                result = self.server.complete(code, request)
            except Exception:
                result = UNAVAILABLE[1]
            self.write_record(result)
        finally:
            self.server.withdraw(code, request)

    def write_record(self, record):
        self.wfile.write(json.dumps(record, allow_nan=False).encode() + b"\n")
        self.wfile.flush()

    def local(self):
        return (self.client_address[0] == "127.0.0.1"
                and self.headers.get_all("Host") == [self.server.authority]
                and self.headers.get_all("Origin", [self.server.origin]) == [self.server.origin]
                and not self.headers.get_all("Transfer-Encoding")
                and self.requestline.split()[1] == self.path)

    def do_GET(self):
        if (not self.local() or self.path not in self.server.static
                or self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")
                or self.headers.get("Sec-Fetch-Dest") in ("iframe", "frame", "object", "embed")):
            return self.answer(*DENIED)
        kind, raw = self.server.static[self.path]
        self.answer(200, raw, kind)

    def do_POST(self):
        required = {"Origin": self.server.origin, "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "same-origin", "Sec-Fetch-Dest": "empty", "Content-Type": "application/json"}
        lengths = self.headers.get_all("Content-Length", [])
        if (not self.local() or any(self.headers.get_all(k) != [v] for k, v in required.items())
                or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                or len(lengths[0]) > 4 or not 2 <= int(lengths[0]) <= 2048):
            return self.answer(*DENIED)
        try:
            size = int(lengths[0])
            raw = self.rfile.read(size)
            data = self.server.engine.model.decode(raw)
            if len(raw) != size or not isinstance(data, dict):
                return self.answer(*DENIED)
        except (ValueError, TypeError, RecursionError):
            return self.answer(*DENIED)
        if self.path == "/pair" and not data:
            return self.pair()
        try:
            status, result = self.server.request(self.path, data)
        except Exception:
            # A broken source or host is different from an explicit refusal. No exception text goes on the wire.
            status, result = UNAVAILABLE
        self.answer(status, result)


def valid_edit(engine, edit):
    if not isinstance(edit, dict):
        return False
    if "useRepositorySettings" in edit:
        return len(edit) == 1 and edit["useRepositorySettings"] is True
    prefs = edit.get("preferences", {})
    return (set(edit) <= {"preferences"} and isinstance(prefs, dict)
            and all(k in engine.strategy.AXES and v in engine.strategy.AXES[k] for k, v in prefs.items()))


class Dashboard(http.server.ThreadingHTTPServer):
    """One operator and one immutable scope. Neither the browser nor another local service can grant access."""
    allow_reuse_address = False

    def server_bind(self):
        # HTTPServer would do a hostname lookup. Bind a fresh numeric IPv4 loopback socket only.
        socketserver.TCPServer.server_bind(self)

    def handle_error(self, request, client_address):
        pass  # A lost connection has no durable consequence and must never produce a private traceback.

    def __init__(self, read, engine, edit, *, clock=time.monotonic):
        self.read, self.engine, self.initial = read, engine, edit
        self.clock = clock
        self.lock = threading.Lock()
        self.pending, self.grants = {}, {}
        self.static = assets()
        context = read()
        self.source = context["source"].copy()
        self.revision = context["sourceRevision"]
        super().__init__(("127.0.0.1", 0), Handler)
        self.authority = "127.0.0.1:" + str(self.server_address[1])
        self.origin = "http://" + self.authority
        self.scope = self.identity(context)

    def identity(self, context):
        # The reader's source includes the repository identity, host, plan, live record, candidate and target.
        return self.engine.model.digest([self.origin, context["source"], context["sourceRevision"]])

    def prune(self):
        now = self.clock()
        for group in (self.pending, self.grants):
            for key in [key for key, item in group.items() if item["until"] <= now]:
                if group is self.pending:
                    group[key]["answer"].set()
                del group[key]

    def begin(self):
        with self.lock:
            self.prune()
            if len(self.pending) + len(self.grants) >= 32:
                return None, None
            while True:
                code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
                if code not in self.pending:
                    break
            request = dict(answer=threading.Event(), until=self.clock() + CHALLENGE_SECONDS)
            self.pending[code] = request
            return code, request

    def withdraw(self, code, request):
        with self.lock:
            if self.pending.get(code) is request:
                del self.pending[code]

    def authorize(self, code):
        """Called only from the original operator terminal. Answer one live request once."""
        return self._authorize(code, "read")

    def _authorize(self, code, permission):
        with self.lock:
            self.prune()
            request = self.pending.get(code)
            if not request or request["answer"].is_set():
                return False
            request["permission"] = permission
            request["answer"].set()
            return True

    def revoke(self):
        with self.lock:
            for request in self.pending.values():
                request["answer"].set()
            self.pending.clear()
            self.grants.clear()

    def complete(self, code, request):
        """Check the request again after reading. A revocation or timeout always wins."""
        with self.lock:
            self.prune()
            if self.pending.get(code) is not request or not request["answer"].is_set():
                return DENIED[1]
        valid = self.identity(self.read()) == self.scope
        with self.lock:
            self.prune()
            if self.pending.get(code) is not request:
                return DENIED[1]
            del self.pending[code]
            if not valid:
                return STALE[1]
            grant, proof = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.grants[grant] = dict(proof=proof, serial=0, until=self.clock() + SESSION_SECONDS,
                                      permission=request["permission"])
            return dict(status="approved", grant=grant, proof=proof, scope=self.scope, ttl=SESSION_SECONDS)

    def credentials(self, body):
        """The caller holds the pairing lock, including at the final point of action."""
        self.prune()
        if (not all(isinstance(body.get(k), str) for k in ("scope", "grant", "proof"))
                or body["scope"] != self.scope):
            return None
        grant = self.grants.get(body["grant"])
        if grant and grant["proof"] == body["proof"]:
            return grant
        return None

    def reading(self, context, edit):
        view = self.engine.compare(context, edit)
        return dict(view=view, presentation=self.engine.presentation(view))

    def present(self, response, grant):
        return response

    def request(self, path, body):
        if not all(isinstance(v, str) for k, v in body.items() if k not in ("edit", "serial")):
            return DENIED
        with self.lock:
            self.prune()
            keys = {"grant", "proof", "scope"}
            if path == "/read":
                keys.update(("serial", "edit"))
            if path not in ("/read", "/access") or set(body) != keys:
                return DENIED
            grant = self.credentials(body)
            if not grant:
                return DENIED
            if path == "/read":
                serial = body["serial"]
                edit = self.initial if body["edit"] is None else body["edit"]
                if type(serial) is not int or not grant["serial"] < serial < 2**53 or not valid_edit(self.engine, edit):
                    return DENIED
                # A control belongs to the display that issued it, even while the next display is loading.
                grant.pop("controls", None)
                grant["serial"] = serial

        # The pre-display check must re-read registration and observations, even for a delayed valid response.
        try:
            context = self.read()
        except Exception:
            with self.lock:
                self.grants.pop(body["grant"], None)
            return UNAVAILABLE
        if self.identity(context) != self.scope:
            with self.lock:
                self.grants.pop(body["grant"], None)
            return STALE
        if path == "/read":
            response = self.reading(context, edit)
        with self.lock:
            if grant is not self.credentials(body):
                return DENIED
            if path == "/access":
                return 200, dict(ttl=max(0, grant["until"] - self.clock()), sourceRevision=context["sourceRevision"])
            if serial != grant["serial"]:
                return DENIED
            return 200, self.present(response, grant)


def terminal():
    """A pipe, file or relayed answer is never the originating interactive session."""
    if os.name != "posix" or not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    incoming, outgoing = sys.stdin.fileno(), sys.stdout.fileno()
    return (os.ttyname(incoming) == os.ttyname(outgoing)
            and os.tcgetpgrp(incoming) == os.getpgrp() and os.fstat(incoming).st_uid == os.geteuid())


def serve(read, engine, edit):
    if not terminal() or not valid_edit(engine, edit):
        raise ValueError("dashboard: use the original terminal")
    with Dashboard(read, engine, edit) as panel:
        source = panel.source
        subject = "delivery " + source["record"] if source["record"] else "proposal " + source["delivery"]
        repo = ascii(Path.cwd().name)
        print(f"Private preview {panel.origin}/\nLocal user {os.geteuid()} · {repo} · {subject} · "
              f"{source['host']} · revision {panel.revision[:10]} · read only for 5 minutes.")
        print("On your own page choose Pair this tab. Type allow and its code here. Never approve a relayed code.")
        thread = threading.Thread(target=panel.serve_forever, daemon=True)
        thread.start()
        try:
            while terminal():
                command = input("allow CODE · revoke · quit > ").strip()
                if not terminal() or command == "quit":
                    break
                if command == "revoke":
                    panel.revoke()
                    print("Access revoked.")
                elif command.startswith("allow ") and panel.authorize(command[6:].upper()):
                    print("Tab approved for read-only access.")
                else:
                    print("No matching request. Check the code on your own page.")
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            panel.revoke()
            panel.shutdown()
            thread.join()
    return 0
