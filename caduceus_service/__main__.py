"""python3 -m caduceus_service. Settings come from the environment."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import sys
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple

from .gate import Gates, Refusal, invalid
from .pantheon import Pantheon, Signer

MAX_BODY = 512 * 1024
REQUESTS_AT_ONCE = 32
ONE = re.compile(r"/api/skills/([^/]+)")
PART = re.compile(r"/api/skills/([^/]+)/(record|proposals|uses|close|withdraw)")
OWNED = re.compile(r"/api/skills/owned/([^/]+)")


class Handler(BaseHTTPRequestHandler):
    server: "Service"
    protocol_version = "HTTP/1.1"
    timeout = 70

    def log_message(self, *args: Any) -> None:
        return None

    def do_GET(self) -> None:
        self._answer("GET")

    def do_POST(self) -> None:
        self._answer("POST")

    def _answer(self, method: str) -> None:
        try:
            if method == "GET" and self.path == "/health":
                broken = len(self.server.gates.broken)
                status = 503 if broken else 200
                body: Dict[str, Any] = {"broken": broken, "receipt_key": self.server.gates.signer.key_hex}
            elif not self._allowed():
                self.close_connection = True
                status, body = 401, {"error": "missing or wrong token"}
            else:
                with self.server.slots:
                    status, body = self._route(method)
        except Refusal as exc:
            status, body = exc.status, {"error": exc.reason}
        except Exception:
            traceback.print_exc()
            status, body = 500, {"error": "internal error"}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self) -> bool:
        got = self.headers.get("Authorization", "").encode("utf-8", "replace")
        return hmac.compare_digest(hashlib.sha256(got).digest(), self.server.want)

    def _body(self) -> Dict[str, Any]:
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            self.close_connection = True
            raise invalid("the request is too large or has no length")
        try:
            body = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError) as exc:
            raise invalid("the request is not valid JSON") from exc
        if not isinstance(body, dict):
            raise invalid("the request must be a JSON object")
        return body

    def _route(self, method: str) -> Tuple[int, Dict[str, Any]]:
        gates = self.server.gates
        if method == "POST":
            body = self._body()
            if self.path == "/api/skills":
                return 201, gates.create(body)
            part = PART.fullmatch(self.path)
            if part and part[2] == "uses":
                return 200, gates.use(part[1], body.get("input"))
            if part and part[2] != "record":
                return 200, gates.change(part[1], part[2], body.get("program"))
            raise Refusal(404, "no such request")
        owned, one, part = (p.fullmatch(self.path) for p in (OWNED, ONE, PART))
        if owned:
            return 200, {"skills": gates.owned_by(urllib.parse.unquote(owned[1]))}
        if one:
            return 200, gates.find(one[1]).brief()
        if part and part[2] == "record":
            return 200, gates.find(part[1]).record()
        raise Refusal(404, "no such request")


class Service(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address: Tuple[str, int], gates: Gates, token: str):
        self.gates = gates
        self.want = hashlib.sha256(("Bearer " + token).encode()).digest()
        self.slots = threading.BoundedSemaphore(REQUESTS_AT_ONCE)
        super().__init__(address, Handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main() -> int:
    def need(name: str) -> str:
        value = os.environ.get(name, "").strip()
        if not value:
            raise SystemExit("caduceus-service: set " + name)
        return value

    host, _, port = os.environ.get("CADUCEUS_ADDR", "127.0.0.1:7460").rpartition(":")
    if not ipaddress.ip_address(host).is_loopback:
        raise SystemExit("caduceus-service: CADUCEUS_ADDR must be a loopback address")
    token, folder = need("CADUCEUS_TOKEN"), need("CADUCEUS_DIR")
    if len(token) < 32:
        raise SystemExit("caduceus-service: CADUCEUS_TOKEN must have at least 32 characters")
    os.umask(0o077)
    os.makedirs(folder, exist_ok=True)
    signer = Signer(os.path.join(folder, "signer.pem"), os.environ.get("CADUCEUS_OPENSSL", "openssl"))
    gates = Gates(folder, Pantheon(need("PANTHEON_URL"), need("PANTHEON_KEY")), signer)
    service = Service((host, int(port)), gates, token)
    print("caduceus-service: listening on %s:%s" % (host, port), flush=True)
    service.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
