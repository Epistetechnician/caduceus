import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from caduceus import readback
from caduceus_service.__main__ import Service
from caduceus_service.gate import Gates
from caduceus_service.pantheon import Pantheon, Signer

TOKEN = secrets.token_hex(32)
SKILL = "skill-0123456789ab"
GOOD = 'import re\ndef run(text):\n    return re.sub("[^a-z0-9]+", "-", text.lower()).strip("-")'
SIMPLER = 'import re\ndef run(text):\n    return "-".join(re.findall("[a-z0-9]+", text.lower()))'
HIDDEN = ["C++ Rocks!", "2026/10/15", "One, Two", "x_y_z", "Tabs\tToo", "A&B", "end.", "(start)", "Mix 3D", "Já"]


def slug(text):
    space = {}
    exec(GOOD, space)
    return space["run"](text)


def checks():
    def check(kind, text, **more):
        return {"kind": kind, "input": text, "value": slug(text), **more}

    return [
        check("visible", "Hello World", id="hello"),
        check("visible", "  Big   Day "),
        check("perturbation", "Hello  World", near="hello"),
        check("negative", "!!!"),
    ] + [check("held_out", text) for text in HIDDEN]


class FakePantheon(BaseHTTPRequestHandler):
    down = False
    forged = False
    calls = 0

    def log_message(self, *args):
        return None

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        fake = FakePantheon
        if fake.down:
            return self.reply(502, {"error": "action_failed"})
        if self.path == "/api/v1/verify/receipt":
            return self.reply(400 if fake.forged else 200, {"valid": not fake.forged})
        fake.calls += 1
        name = "act-%d" % fake.calls
        slow = "while True" in body["stdin"]
        done = None
        if not slow:
            done = subprocess.run([sys.executable, "-I", "-c", body["code"]], input=body["stdin"].encode(), capture_output=True)
        self.reply(200, {
            "id": name,
            "exit_code": None if slow else done.returncode,
            "timed_out": slow,
            "stdout": "" if slow else done.stdout.decode("utf-8", "replace"),
            "stderr": "",
            "receipt": {"canonical_payload": "pantheon.action.v1|id=%s|principal=x" % name, "hybrid_signature": {}},
        })

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % server.server_address[1]


class ServiceTest(unittest.TestCase):
    def setUp(self):
        FakePantheon.down = FakePantheon.forged = False
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakePantheon)
        self.pantheon = serve(fake)
        self.addCleanup(fake.server_close)
        self.addCleanup(fake.shutdown)
        self.start()

    def start(self):
        signer = Signer(os.path.join(self.dir, "signer.pem"))
        self.gates = Gates(self.dir, Pantheon(self.pantheon, "key"), signer)
        service = Service(("127.0.0.1", 0), self.gates, TOKEN)
        self.url = serve(service)
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)

    def send(self, path, body=None, token=TOKEN):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data, {"Authorization": "Bearer " + token})
        try:
            with urllib.request.urlopen(request) as answer:
                return answer.status, json.load(answer)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    def open(self, **more):
        return self.send("/api/skills", {"id": SKILL, "owner": "ann", "name": "slugs", "checks": checks(), **more})

    def offer(self, program):
        return self.send("/api/skills/%s/proposals" % SKILL, {"program": program})

    def use(self, text):
        return self.send("/api/skills/%s/uses" % SKILL, {"input": text})

    def record(self):
        return self.send("/api/skills/%s/record" % SKILL)[1]

    def check_signature(self, receipt):
        self.assertTrue(self.gates.signer.signed(receipt))
        self.assertTrue(receipt["canonical_payload"].startswith("caduceus.skill.v1|"))

    def test_a_skill_is_let_in_used_replaced_and_withdrawn(self):
        status, opened = self.open()
        self.assertEqual(status, 201, opened)
        self.check_signature(opened["receipt"])
        self.assertEqual(self.use("Hello World")[0], 409)
        status, brief = self.send("/api/skills/" + SKILL)
        self.assertEqual((brief["state"], brief["usable"], brief["hidden_checks"]), ("open", False, 10))
        self.assertNotIn("Rocks", json.dumps(brief))

        status, first = self.offer(GOOD)
        self.assertEqual((status, first["decision"], first["version"]), (200, "accept", 1), self.record())
        self.check_signature(first["receipt"])
        status, used = self.use("New Input, Never Seen")
        self.assertEqual((status, used["output"], used["version"]), (200, "new-input-never-seen", 1))
        self.check_signature(used["receipt"])

        calls = FakePantheon.calls
        status, again = self.offer(GOOD)
        self.assertEqual((again["decision"], again["proposals_left"], FakePantheon.calls), ("accept", 19, calls))

        self.start()
        self.assertEqual(self.gates.broken, [])
        self.assertEqual(self.offer(GOOD + "\ndef run(text):\n    return 'x'")[1]["decision"], "reject")
        status, second = self.offer(SIMPLER)
        self.assertEqual((second["decision"], second["version"], second["proposals_left"]), ("accept", 2, 17), self.record())
        self.assertEqual(self.send("/api/skills/" + SKILL)[1]["program"], SIMPLER)

        record = self.record()
        path = os.path.join(self.dir, "copy.jsonl")
        with open(path, "w") as fh:
            for entry in record["ledger"]:
                fh.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
        seen = readback.verify_file(path)
        self.assertIn("ledger=%d:%s" % (seen["size"], seen["root"]), record["last_receipt"]["canonical_payload"])
        self.assertNotIn("Rocks", json.dumps(record["ledger"]))

        self.assertEqual(self.send("/api/skills/%s/close" % SKILL, {})[0], 200)
        self.assertEqual(self.offer("def run(t): return t")[0], 409)
        self.assertEqual(self.use("a b")[0], 200)
        self.assertEqual(self.send("/api/skills/%s/withdraw" % SKILL, {})[1]["state"], "withdrawn")
        self.assertEqual(self.use("a b")[0], 409)
        self.assertEqual(self.send("/api/skills/%s/withdraw" % SKILL, {})[0], 409)
        self.start()
        self.assertEqual(self.use("a b")[0], 409)
        self.assertEqual(self.send("/api/skills/owned/ann")[1]["skills"][0]["state"], "withdrawn")
        self.assertEqual(self.send("/api/skills/owned/bob")[1]["skills"], [])

    def test_bad_skills_are_kept_out(self):
        self.open()
        memorised = "def run(t):\n    return %r.get(t, '')" % {"Hello World": "hello-world", "  Big   Day ": "big-day", "Hello  World": "hello-world"}
        two_faced = GOOD + "\nimport json, sys\nmany = len(sys._getframe(1).f_globals.get('inputs', [])) > 1\nhonest = run\ndef run(text):\n    return honest(text) if many else 'gotcha'"
        for name, program in {
            "memorised": memorised,
            "crash": "raise SystemExit(0)",
            "endless": "while True: pass",
            "not text": "def run(t): return 5",
            "too long": "def run(t): return 'a' * 100000",
            "nothing": "x = 1",
            "forged output": "import os\nos.write(1, b'[]')\nos._exit(0)",
            "not python": "def run(:",
            "behaves only while tested": two_faced,
        }.items():
            with self.subTest(name):
                status, answer = self.offer(program)
                self.assertEqual((status, answer["decision"]), (200, "reject"), self.record()["decisions"][-1]["reason_codes"])
                self.assertEqual(set(answer), {"decision", "accepted", "proposal", "version", "proposals_left", "receipt"})
        lanes = self.record()["decisions"][-1]["lanes"]
        self.assertTrue(lanes["retention"]["detail"].startswith("failing: alone:"), lanes)
        self.assertEqual(lanes["behavior_equivalence"]["status"], "Checked")
        self.assertEqual(self.use("a b")[0], 409)

    def test_unsteady_skills_are_quarantined(self):
        loose = checks()
        for check in loose:
            if check["value"]:
                check["expect"] = "contains"
        self.open(checks=loose)
        unsteady = GOOD + "\nimport os\nfirst = run\ndef run(text):\n    out = first(text)\n    return out + os.urandom(4).hex() if out else out"
        status, answer = self.offer(unsteady)
        self.assertEqual((status, answer["decision"]), (200, "quarantine"), self.record())
        self.assertEqual(self.use("a b")[0], 409)
        self.assertEqual(self.offer(unsteady)[1]["proposals_left"], 19)

    def test_an_outage_costs_nothing(self):
        self.open(proposals=1)
        FakePantheon.down = True
        self.assertEqual(self.offer(GOOD)[0], 503)
        FakePantheon.down, FakePantheon.forged = False, True
        self.assertEqual(self.offer(GOOD)[0], 503)
        FakePantheon.forged = False
        self.assertEqual(self.offer(GOOD)[1]["decision"], "accept")
        self.assertEqual(self.offer(SIMPLER)[0], 409)

    def test_a_crash_after_an_accept_still_lets_the_skill_in(self):
        self.open()
        gate = self.gates.find(SKILL)
        gate._release = lambda verdict: (_ for _ in ()).throw(OSError("crash"))
        self.assertEqual(self.offer(GOOD)[0], 500)
        self.start()
        self.assertEqual(self.gates.find(SKILL).version(), 1)
        self.assertEqual(self.use("a b")[1]["output"], "a-b")

    def test_changed_files_are_not_trusted(self):
        self.open()
        self.offer(GOOD)
        folder = os.path.join(self.dir, "skills", SKILL)
        program = os.path.join(folder, "programs", self.record()["ledger"][-1]["body"]["program"])
        for path, old, new in [
            (program, "lower", "upper"),
            (os.path.join(folder, "skill.json"), "c-rocks", "c-rolls"),
            (os.path.join(folder, "ledger.jsonl"), "accept", "reject"),
            (os.path.join(folder, "receipt.json"), "version=1", "version=2"),
        ]:
            with self.subTest(path):
                with open(path) as fh:
                    text = fh.read()
                self.assertIn(old, text)
                with open(path, "w") as fh:
                    fh.write(text.replace(old, new))
                self.start()
                self.assertEqual(self.use("a b")[0], 503)
                self.assertEqual(self.send("/health")[0], 503)
                with open(path, "w") as fh:
                    fh.write(text)
        with open(os.path.join(folder, "ledger.jsonl")) as fh:
            lines = fh.readlines()
        with open(os.path.join(folder, "ledger.jsonl"), "w") as fh:
            fh.writelines(lines[:-1])
        self.start()
        self.assertEqual(self.use("a b")[0], 503)

    def test_bad_requests_are_refused(self):
        self.assertEqual(self.send("/api/skills/" + SKILL, token="wrong")[0], 401)
        self.assertEqual(self.send("/health", token="wrong")[1]["broken"], 0)
        good = checks()
        easy = [{**c, "value": ""} for c in good]
        for name, more in {
            "bad id": {"id": "../up"},
            "no checks": {"checks": []},
            "too few hidden": {"checks": good[:-1]},
            "same input twice": {"checks": good + [good[0]]},
            "unknown field": {"checks": [{**good[0], "note": 1}] + good[1:]},
            "regex": {"checks": [{**good[0], "expect": "regex"}] + good[1:]},
            "no neighbour": {"checks": good[:2] + [{**good[2], "near": "nope"}] + good[3:]},
            "too easy": {"checks": easy},
            "not text": {"checks": [{**good[0], "value": 5}] + good[1:]},
            "half a character": {"name": "\ud800"},
            "too many proposals": {"proposals": 101},
            "a yes for a number": {"proposals": True},
            "extra": {"extra": 1},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.open(**more)[0], 400)
        self.assertEqual(self.open()[0], 201)
        self.assertEqual(self.open()[0], 409)
        self.assertEqual(self.offer("")[0], 400)
        self.assertEqual(self.offer("#" * 13000)[0], 400)
        self.assertEqual(self.send("/api/skills/skill-ffffffffffff")[0], 404)
        self.assertEqual(self.send("/api/skills/%s/nope" % SKILL, {})[0], 404)
        self.gates.find(SKILL).busy.acquire()
        self.assertEqual(self.offer(GOOD)[0], 429)


if __name__ == "__main__":
    unittest.main()
