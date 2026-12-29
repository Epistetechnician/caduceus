"""Runs a skill in Pantheon's sandbox and signs this service's receipts."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness.py"), encoding="utf-8") as _fh:
    HARNESS = _fh.read()
CALL_LIMIT_SECONDS = 25


class Unavailable(Exception):
    """The skill could not be run. This says nothing about the skill."""


@dataclass(frozen=True)
class Run:
    action: str
    answers: List[Optional[str]]
    receipt: Dict[str, Any]
    finished: bool


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any) -> None:
        return None


class Pantheon:
    def __init__(self, url: str, key: str):
        self.url = url.rstrip("/")
        self.key = key
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        request = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        try:
            with self._opener.open(request, timeout=CALL_LIMIT_SECONDS) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise Unavailable("Pantheon refused (%d)" % exc.code) from exc
        except (OSError, ValueError) as exc:
            raise Unavailable("no usable answer from Pantheon") from exc

    def run(self, program: str, inputs: List[str], limit: int) -> Run:
        body = {"action": "python.run", "code": HARNESS, "stdin": json.dumps([program, inputs, limit])}
        got = self._post("/api/v1/actions", body)
        try:
            finished = got["exit_code"] == 0 and not got["timed_out"]
            action, stdout, receipt = str(got["id"]), got["stdout"], dict(got["receipt"])
        except (KeyError, TypeError, ValueError) as exc:
            raise Unavailable("no usable answer from Pantheon") from exc
        answers: Any = None
        if finished:
            try:
                answers = json.loads(stdout)
            except ValueError:
                pass
        well_formed = (
            isinstance(answers, list)
            and len(answers) == len(inputs)
            and all(a is None or isinstance(a, str) for a in answers)
        )
        return Run(action, answers if well_formed else [None] * len(inputs), receipt, well_formed)

    def check_receipt(self, run: Run) -> None:
        payload = str(run.receipt.get("canonical_payload", ""))
        if not payload.startswith("pantheon.action.v1|id=%s|" % run.action):
            raise Unavailable("Pantheon's receipt is for another action")
        got = self._post("/api/v1/verify/receipt", {**run.receipt, "require_full_slh_dsa": True})
        if got.get("valid") is not True:
            raise Unavailable("Pantheon's receipt did not verify")


class Signer:
    """Ed25519 through the openssl program: the standard library has no signatures."""

    def __init__(self, path: str, openssl: str = "openssl"):
        self.path = path
        self.openssl = openssl
        if not os.path.exists(path):
            made = path + ".new"
            old = os.umask(0o077)
            try:
                self._openssl("genpkey", "-algorithm", "ed25519", "-out", made)
            finally:
                os.umask(old)
            os.replace(made, path)
        der = self._openssl("pkey", "-in", path, "-pubout", "-outform", "DER")
        self.key_hex = der[-32:].hex()

    def _openssl(self, *args: str) -> bytes:
        done = subprocess.run([self.openssl, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if done.returncode != 0:
            raise RuntimeError("openssl %s failed" % args[0])
        return done.stdout

    def sign(self, line: str) -> Dict[str, str]:
        with tempfile.NamedTemporaryFile() as fh:
            fh.write(line.encode())
            fh.flush()
            signature = self._openssl("pkeyutl", "-sign", "-inkey", self.path, "-rawin", "-in", fh.name)
        if len(signature) != 64:
            raise RuntimeError("unexpected signature size")
        return {"canonical_payload": line, "signature_hex": signature.hex()}

    def signed(self, receipt: Dict[str, str]) -> bool:
        return self.sign(receipt["canonical_payload"]) == receipt
