"""One gate per skill: its checks, the skills offered to it, and the one let in.

Everything that was decided is read back from the skill's ledger, so a restart
cannot change an answer. Files beside the ledger hold only what a digest in the
ledger can confirm.
"""

from __future__ import annotations

import datetime
import json
import os
import random
import re
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from caduceus import controls, lanes, readback
from caduceus.admission import AdmissionPolicy, evaluate
from caduceus.candidate import REQUIRED_ARMS, REQUIRED_NONCLAIM, Candidate
from caduceus.contract import ContractPolicy, Probe, SkillContract, make_probe, validate_contract
from caduceus.digest import DigestError, domain_digest, sha256_hex
from caduceus.ledger import Ledger, LedgerError
from caduceus.probes import Skill
from caduceus.protected import build_suite, retention_gate

from .pantheon import HARNESS, Pantheon, Run, Signer, Unavailable

FORMAT = "caduceus.skill.v1"
SKILL_ID = re.compile(r"skill-[0-9a-f]{12,64}")
CHECK_ID = re.compile(r"[A-Za-z0-9_.-]{1,40}")
EXPECT = ("exact", "contains", "not_contains")
MINIMUM = ContractPolicy(min_visible=2, min_held_out=10, min_perturbation=1, min_negative=1)
MAX_CHECKS = 200
MAX_INPUTS = 40_000
MAX_ANSWERS = 30_000
MAX_ANSWER = 4_000
MAX_PROGRAM = 12_000
MAX_USE_INPUT = 16_000
MAX_PROPOSALS = 100
MAX_SKILLS = 256
SINGLES = 8
SINGLES_AT_ONCE = 4
SEEDS = [11, 22]


class Refusal(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def invalid(reason: str) -> Refusal:
    return Refusal(400, reason)


def _size(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False).encode())


def _text(value: Any, name: str, most: int, least: int = 1) -> str:
    if not isinstance(value, str) or not least <= len(value.strip()):
        raise invalid("%s must be text" % name)
    try:
        size = _size(value)
    except UnicodeEncodeError as exc:
        raise invalid("%s is not valid text" % name) from exc
    if size > most:
        raise invalid("%s is too long" % name)
    return value


def _write(path: str, text: str) -> None:
    made = path + ".new"
    with open(made, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(made, path)
    folder = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_checks(name: str, checks: Any) -> SkillContract:
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise invalid("give a list of at most %d checks" % MAX_CHECKS)
    limit = min(MAX_ANSWER, MAX_ANSWERS // len(checks))
    probes: List[Probe] = []
    for i, check in enumerate(checks):
        where = "check %d" % (i + 1)
        if not isinstance(check, dict) or set(check) - {"id", "kind", "input", "expect", "value", "near"}:
            raise invalid("%s has unknown fields" % where)
        text = _text(check.get("input"), where + " input", 8_000, 0)
        value = _text(check.get("value"), where + " value", limit, 0)
        expect = check.get("expect", "exact")
        if expect not in EXPECT:
            raise invalid("%s: expect must be one of %s" % (where, ", ".join(EXPECT)))
        if expect != "exact" and not value:
            raise invalid("%s: value must not be empty" % where)
        cid, near = check.get("id", "c%d" % (i + 1)), check.get("near")
        if not isinstance(cid, str) or not CHECK_ID.fullmatch(cid):
            raise invalid("%s has a bad id" % where)
        if near is not None and not isinstance(near, str):
            raise invalid("%s: near must be the id of a visible check" % where)
        probes.append(make_probe(cid, str(check.get("kind")), text, expect, value, near))
    if len({p.input for p in probes}) != len(probes):
        raise invalid("two checks have the same input")
    if sum(_size(p.input) for p in probes) > MAX_INPUTS:
        raise invalid("the inputs are too long in total")
    review = datetime.date.today() + datetime.timedelta(days=365)
    contract = SkillContract(
        name=name,
        io_schema=(("input", "string"), ("output", "string")),
        preconditions=(),
        side_effect_class="none",
        max_output_chars=limit,
        probes=tuple(probes),
        expiry_review_date=review.isoformat(),
    )
    problems = validate_contract(contract, MINIMUM)
    if problems:
        raise invalid("the checks cannot be used: " + ", ".join(problems[:5]))
    ideal = {p.input: p.expect_dict()["value"] if p.expect_dict()["type"] != "not_contains" else "" for p in probes}
    if not _judged_useful(contract, ideal.__getitem__):
        raise invalid("the checks are too easy: a skill that does nothing useful passes too many of them")
    return contract


def _empty(_: str) -> str:
    return ""


def _echo(text: str) -> str:
    return text


def _noise(text: str) -> str:
    return sha256_hex(text.encode("utf-8", "replace"))[:12]


def _differences(contract: SkillContract, skill: Skill, other: Skill) -> List[float]:
    mine = controls.run_probes(skill, contract.probes, contract.max_output_chars)
    theirs = controls.run_probes(other, contract.probes, contract.max_output_chars)
    return [float(mine[p.probe_id].passed) - float(theirs[p.probe_id].passed) for p in contract.probes]


def _useful(contract: SkillContract, skill: Skill) -> Any:
    fakes = {"empty": _empty, "echo": _echo, "noise": _noise}
    return controls.indispensability(lambda parts: parts["skill"], {"skill": skill}, "skill", fakes, contract)


def _judged_useful(contract: SkillContract, ideal: Skill) -> bool:
    prereg = {"n": len(contract.probes), "min_effect_micro": 1}
    beats = lanes.lane_controls(
        _differences(contract, ideal, _empty), _differences(contract, ideal, _noise), prereg, SEEDS[0]
    )
    return _useful(contract, ideal).ok and beats["status"] == "Checked"


def _contract_from(doc: Dict[str, Any]) -> SkillContract:
    probes = [
        make_probe(p["probe_id"], p["kind"], p["input"], p["expect"]["type"], p["expect"]["value"], p["neighbor_of"])
        for p in doc["probes"]
    ]
    return SkillContract(
        name=doc["name"],
        io_schema=tuple(sorted(doc["io_schema"].items())),
        preconditions=tuple(doc["preconditions"]),
        side_effect_class=doc["side_effect_class"],
        max_output_chars=doc["max_output_chars"],
        probes=tuple(probes),
        expiry_review_date=doc["expiry_review_date"],
    )


class Gate:
    def __init__(self, folder: str, signer: Signer):
        self.folder = folder
        self.signer = signer
        self.busy = threading.Lock()
        doc = _read_json(self._path("skill.json"))
        self.id: str = doc["id"]
        self.owner: str = doc["owner"]
        self.name: str = doc["name"]
        self.about: str = doc["about"]
        self.salt: str = doc["salt"]
        self.proposals: int = doc["proposals"]
        self.contract = _contract_from(doc["contract"])
        self.ledger = Ledger(self._path("ledger.jsonl"))
        self._audit(domain_digest("caduceus.gate.v1", doc))
        self._finish_release()

    def _path(self, *parts: str) -> str:
        return os.path.join(self.folder, *parts)

    @classmethod
    def create(cls, folder: str, signer: Signer, doc: Dict[str, Any]) -> "Gate":
        os.makedirs(os.path.join(folder, "programs"))
        os.makedirs(os.path.join(folder, "records"))
        _write(os.path.join(folder, "skill.json"), json.dumps(doc))
        held_out = [p for p in _contract_from(doc["contract"]).probes if p.kind == "held_out"]
        ledger = Ledger(os.path.join(folder, "ledger.jsonl"))
        ledger.append("audit_note", {"event": "opened", "gate": domain_digest("caduceus.gate.v1", doc)})
        ledger.append("holdout_commitment", {"commitment": lanes.holdout_commitment(held_out)})
        return cls(folder, signer)

    def _audit(self, gate: str) -> None:
        """Refuses a skill whose files do not match its ledger or its last receipt."""
        first = self.ledger.entries[:1]
        if not first or first[0]["body"].get("gate") != gate:
            raise LedgerError("the checks do not match the ledger")
        self.readback()
        for name in self._programs():
            self.program(name)
        if os.path.exists(self._path("receipt.json")):
            receipt = _read_json(self._path("receipt.json"))
            facts = dict(f.split("=", 1) for f in receipt["canonical_payload"].split("|")[1:])
            size, _, root = facts["ledger"].partition(":")
            if not self.signer.signed(receipt) or self.ledger.head(int(size)).root != root:
                raise LedgerError("the ledger does not match the last receipt")

    def readback(self) -> None:
        head = self.ledger.head()
        seen = readback.verify_file(self.ledger.path)
        if (seen["root"], seen["size"]) != (head.root, head.size):
            raise LedgerError("the two ledger readers disagree")

    def _finish_release(self) -> None:
        """A crash can fall between an accept and its release. The accept stands."""
        verdicts, releases = self.verdicts(), self.ledger.find("release")
        accepted = [v for v in verdicts if v["decision"] == "accept"]
        for verdict in accepted[len(releases):]:
            self._release(verdict)

    def _release(self, verdict: Dict[str, Any]) -> None:
        self.ledger.append(
            "release",
            {
                "candidate_id": verdict["candidate_id"],
                "program": verdict["program"],
                "version": len(self.ledger.find("release")) + 1,
                "verdict_digest": verdict["verdict_digest"],
            },
        )

    def verdicts(self) -> List[Dict[str, Any]]:
        return [e["body"] for e in self.ledger.find("verdict")]

    def _programs(self) -> List[str]:
        return [e["body"]["program"] for e in self.ledger.find("release")]

    def version(self) -> int:
        return len(self._programs())

    def _happened(self, event: str) -> bool:
        return any(e["body"].get("event") == event for e in self.ledger.find("audit_note"))

    def state(self) -> str:
        if self._happened("withdrawn"):
            return "withdrawn"
        if self._happened("closed"):
            return "closed"
        return "used_up" if len(self.verdicts()) >= self.proposals else "open"

    def program(self, digest: str) -> str:
        with open(self._path("programs", digest), encoding="utf-8", newline="") as fh:
            text = fh.read()
        if sha256_hex(text.encode()) != digest:
            raise LedgerError("a stored program was changed")
        return text

    def current(self) -> Optional[str]:
        programs = self._programs()
        return programs[-1] if programs and self.state() != "withdrawn" else None

    def receipt(self, action: str, facts: str) -> Dict[str, str]:
        head = self.ledger.head()
        line = "%s|action=%s|skill=%s|%s|ledger=%d:%s|epoch=%d" % (
            FORMAT, action, self.id, facts, head.size, head.root, time.time(),
        )
        receipt = self.signer.sign(line)
        _write(self._path("receipt.json"), json.dumps(receipt))
        return receipt

    def opened(self) -> Dict[str, Any]:
        checks = domain_digest("caduceus.salted.v1", [self.salt, self.contract.digest()])
        facts = "name=%s|checks=%d|contract=%s|proposals=%d" % (
            sha256_hex(self.name.encode()), len(self.contract.probes), checks, self.proposals,
        )
        return {"receipt": self.receipt("opened", facts)}

    def summary(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "about": self.about,
            "state": self.state(),
            "version": self.version(),
        }

    def brief(self) -> Dict[str, Any]:
        current = self.current()
        return {
            **self.summary(),
            "owner": self.owner,
            "usable": current is not None,
            "program": self.program(current) if current else None,
            "max_answer_bytes": self.contract.max_output_chars,
            "checks": [_shown(p) for p in self.contract.probes if p.kind != "held_out"],
            "hidden_checks": len(self.contract.probes_of("held_out")),
            "proposals_left": max(0, self.proposals - len(self.verdicts())),
            "review_by": self.contract.expiry_review_date,
        }

    def record(self) -> Dict[str, Any]:
        decisions = []
        for number, verdict in enumerate(self.verdicts(), 1):
            decisions.append({**verdict, "proposal": number, **_read_json(self._path("records", "%d.json" % number))})
        return {
            **self.summary(),
            "salt": self.salt,
            "decisions": decisions,
            "ledger": self.ledger.entries,
            "last_receipt": _read_json(self._path("receipt.json")),
            "receipt_key": self.signer.key_hex,
        }

    def decision(self, number: int) -> Dict[str, Any]:
        verdict = self.verdicts()[number - 1]
        version = sum(v["decision"] == "accept" for v in self.verdicts()[:number])
        facts = "proposal=%d|program=%s|decision=%s|version=%d" % (
            number, verdict["program"], verdict["decision"], version,
        )
        return {
            "decision": verdict["decision"],
            "accepted": verdict["decision"] == "accept",
            "proposal": number,
            "version": version,
            "proposals_left": max(0, self.proposals - len(self.verdicts())),
            "receipt": self.receipt("decided", facts),
        }

    def end(self, event: str) -> Dict[str, Any]:
        state = self.state()
        if state == "withdrawn" or (state == "closed" and event == "closed"):
            raise Refusal(409, "the skill is already " + state)
        self.ledger.append("audit_note", {"event": event})
        return {"state": event, "receipt": self.receipt(event, "version=%d" % self.version())}

    def propose(self, pantheon: Pantheon, program: str) -> Dict[str, Any]:
        digest = sha256_hex(program.encode())
        for number, verdict in enumerate(self.verdicts(), 1):
            if verdict["program"] == digest:
                return self.decision(number)
        if self.state() != "open":
            raise Refusal(409, "the skill takes no more proposals")
        _write(self._path("programs", digest), program)
        number = len(self.verdicts()) + 1
        candidate = self._candidate(digest)
        cid = candidate.candidate_id
        first = {"candidate_id": cid, "candidate_digest": candidate.digest(), "kind": candidate.kind, "program": digest}
        self.ledger.append("candidate", first)
        self.ledger.append("prediction_lock", {"candidate_id": cid, "min_effect_micro": self._least_gain()})
        batch, singles = self._try(pantheon, program)
        actions = [batch.action] + [run.action for _, run in singles]
        self.ledger.append("assessment", {"candidate_id": cid, "actions": actions})
        evidence = self._evidence(candidate, number, batch, singles)
        verdict = evaluate(candidate, AdmissionPolicy(), evidence)
        record = {
            "lanes": evidence,
            "answers": batch.answers,
            "single_answers": {pid: run.answers[0] for pid, run in singles},
            "action_receipt": batch.receipt,
        }
        _write(self._path("records", "%d.json" % number), json.dumps(record))
        body = {
            "candidate_id": cid,
            "program": digest,
            "decision": verdict.decision,
            "verdict_digest": verdict.digest(),
            "reason_codes": list(verdict.reason_codes),
        }
        self.ledger.append("verdict", body)
        if verdict.decision == "accept":
            self._release(body)
        return self.decision(number)

    def _least_gain(self) -> int:
        """The first version must beat an empty answer. A later one must not be worse."""
        return 0 if self._programs() else 1

    def _candidate(self, digest: str) -> Candidate:
        programs = self._programs()
        return Candidate(
            candidate_id="%s-%d" % (self.id, len(self.ledger.find("candidate")) + 1),
            kind="skill_refine" if programs else "skill_create",
            parent_digest=programs[-1] if programs else sha256_hex(b""),
            tenant_scope=self.owner,
            paths=("skills/%s/%s" % (self.id, digest),),
            preregistration={
                "metric": "probe_pass_diff",
                "threshold_micro": 0,
                "min_effect_micro": self._least_gain(),
                "alpha_micro": 50_000,
                "n": len(self.contract.probes),
                "seeds": SEEDS,
                "arms": list(REQUIRED_ARMS),
                "holdout_commitment": self.ledger.find("holdout_commitment")[0]["body"]["commitment"],
                "max_search_cost_units": self.proposals,
            },
            compute_budget=1 + SINGLES,
            spend_budget_micro_usd=0,
            rollback_plan_digest=sha256_hex(b"withdraw"),
            nonclaims=(REQUIRED_NONCLAIM,),
            proposer="pantheon-agent",
        )

    def _try(self, pantheon: Pantheon, program: str) -> Tuple[Run, List[Tuple[str, Run]]]:
        """Runs every check at once, then a random few alone, exactly as in real use."""
        probes, limit = self.contract.probes, self.contract.max_output_chars
        batch = pantheon.run(program, [p.input for p in probes], limit)
        pantheon.check_receipt(batch)
        if not batch.finished:
            return batch, []
        chosen = random.SystemRandom().sample(probes, min(SINGLES, len(probes)))
        with ThreadPoolExecutor(SINGLES_AT_ONCE) as pool:
            runs = list(pool.map(lambda p: pantheon.run(program, [p.input], limit), chosen))
        return batch, [(p.probe_id, run) for p, run in zip(chosen, runs)]

    def _answers_of(self, number: int) -> Skill:
        answers = _read_json(self._path("records", "%d.json" % number))["answers"]
        return self._replay(answers)

    def _replay(self, answers: List[Optional[str]]) -> Skill:
        table = {p.input: a for p, a in zip(self.contract.probes, answers)}
        return table.__getitem__

    def _evidence(
        self, candidate: Candidate, number: int, batch: Run, singles: List[Tuple[str, Run]]
    ) -> Dict[str, Dict[str, str]]:
        contract, prereg = self.contract, candidate.preregistration
        skill = self._replay(batch.answers)
        accepted = [n for n, v in enumerate(self.verdicts(), 1) if v["decision"] == "accept"]
        base = self._answers_of(accepted[-1]) if accepted else _empty
        behavior = controls.compare_behavior(base, skill, contract, "improvement")

        alone = {pid: run.answers[0] for pid, run in singles}
        together = {p.probe_id: a for p, a in zip(contract.probes, batch.answers)}
        failing = retention_gate(build_suite(self.id, [contract]), lambda _: skill)
        for probe in contract.probes:
            if probe.probe_id in alone and not controls.run_probes(
                lambda _: alone[probe.probe_id], [probe], contract.max_output_chars
            )[probe.probe_id].passed:
                failing.append("alone:" + probe.probe_id)

        report = {
            "candidate_digest": candidate.digest(),
            "before": list(behavior.base_pass["held_out"]),
            "after": list(behavior.cand_pass["held_out"]),
            "n": prereg["n"],
            "seeds": prereg["seeds"],
            "environment_digest": sha256_hex(HARNESS.encode()),
            "search_cost_units": number,
            "controls": ["empty", "echo", "noise"],
        }
        cid = candidate.candidate_id
        self.ledger.append(
            "lyre_report", {"candidate_id": cid, "report_digest": domain_digest("caduceus.lyre.v1", report)}
        )
        self.readback()

        def rates(passed: Dict[str, Tuple[int, int]]) -> Dict[str, int]:
            return {kind: good * 1_000_000 // total for kind, (good, total) in passed.items()}

        checked = {"status": "Checked", "detail": ""}
        results = {
            "preregistration": checked,
            "prediction_lock": lanes.lane_prediction_lock(self.ledger, cid),
            "holdout": lanes.lane_holdout(
                prereg["holdout_commitment"],
                contract.probes_of("held_out"),
                [p.probe_id for p in contract.probes if p.kind != "held_out"],
            ),
            "controls": lanes.lane_controls(
                _differences(contract, skill, base), _differences(contract, skill, _noise), prereg, SEEDS[0]
            ),
            "non_inferiority": lanes.lane_non_inferiority(rates(behavior.base_pass), rates(behavior.cand_pass)),
            "independent_verification": lanes.lane_independent_verification(
                {"ledger_readback": "Checked", "sandbox_receipt": "Checked"}
            ),
            "retention": lanes.lane_retention(failing),
            "behavior_equivalence": lanes.lane_behavior(behavior),
            "instrument_validity": lanes.lane_instrument_validity(
                sum(together[pid] == answer for pid, answer in alone.items()), len(alone)
            ),
            "search_cost": lanes.lane_search_cost(number, prereg["max_search_cost_units"]),
            "indispensability": lanes.lane_indispensability(_useful(contract, skill)),
            "lyre_report": lanes.lane_lyre_report(report, candidate),
            "signature": lanes.lane_signature(candidate, [], "caduceus-service"),
        }
        return {k: {"status": v["status"], "detail": v.get("detail", "")} for k, v in results.items()}

    def use(self, pantheon: Pantheon, text: str) -> Dict[str, Any]:
        version, digest = self.version(), self.current()
        if digest is None:
            raise Refusal(409, "the skill has no version that may be used")
        run = pantheon.run(self.program(digest), [text], self.contract.max_output_chars)
        output = run.answers[0]
        facts = "version=%d|program=%s|input=%s|output=%s|run=%s" % (
            version, digest, sha256_hex(text.encode()),
            "none" if output is None else sha256_hex(output.encode()), run.action,
        )
        line = "%s|action=used|skill=%s|%s|epoch=%d" % (FORMAT, self.id, facts, time.time())
        return {
            "version": version,
            "program": digest,
            "output": output,
            "action_receipt": run.receipt,
            "receipt": self.signer.sign(line),
        }


def _shown(probe: Probe) -> Dict[str, Any]:
    expect = probe.expect_dict()
    shown = {"id": probe.probe_id, "kind": probe.kind, "input": probe.input}
    shown.update(expect=expect["type"], value=expect["value"])
    if probe.neighbor_of:
        shown["near"] = probe.neighbor_of
    return shown


class Gates:
    def __init__(self, folder: str, pantheon: Pantheon, signer: Signer):
        self.pantheon = pantheon
        self.signer = signer
        self.folder = os.path.join(folder, "skills")
        self.broken: List[str] = []
        self._gates: Dict[str, Gate] = {}
        self._adding = threading.Lock()
        os.makedirs(self.folder, exist_ok=True)
        for name in sorted(os.listdir(self.folder)):
            path = os.path.join(self.folder, name)
            if name.endswith(".new"):
                shutil.rmtree(path)
                continue
            try:
                self._gates[name] = Gate(path, signer)
            except (OSError, ValueError, KeyError, TypeError, LedgerError, DigestError, readback.ReadbackError) as exc:
                print("caduceus-service: %s cannot be used: %s" % (name, exc), flush=True)
                self.broken.append(name)

    def find(self, skill: str) -> Gate:
        gate = self._gates.get(skill)
        if gate is None:
            raise Refusal(503, "the skill's record is damaged") if skill in self.broken else Refusal(404, "no such skill")
        return gate

    def owned_by(self, owner: str) -> List[Dict[str, Any]]:
        return [g.summary() for g in list(self._gates.values()) if g.owner == owner]

    def create(self, new: Dict[str, Any]) -> Dict[str, Any]:
        if set(new) - {"id", "owner", "name", "about", "checks", "proposals"}:
            raise invalid("unknown fields")
        skill, proposals = new.get("id"), new.get("proposals", 20)
        if not isinstance(skill, str) or not SKILL_ID.fullmatch(skill):
            raise invalid("bad skill id")
        if type(proposals) is not int or not 1 <= proposals <= MAX_PROPOSALS:
            raise invalid("proposals must be 1 to %d" % MAX_PROPOSALS)
        name = _text(new.get("name"), "name", 200)
        contract = read_checks(name, new.get("checks"))
        doc = {
            "id": skill,
            "owner": _text(new.get("owner"), "owner", 200),
            "name": name,
            "about": _text(new.get("about", ""), "about", 2_000, 0),
            "salt": secrets.token_hex(32),
            "proposals": proposals,
            "contract": contract.as_dict(),
        }
        with self._adding:
            path = os.path.join(self.folder, skill)
            if skill in self._gates or os.path.exists(path):
                raise Refusal(409, "the skill already exists")
            if len(self._gates) >= MAX_SKILLS:
                raise Refusal(429, "too many skills")
            Gate.create(path + ".new", self.signer, doc)
            os.replace(path + ".new", path)
            gate = self._gates[skill] = Gate(path, self.signer)
        return gate.opened()

    def change(self, skill: str, what: str, program: Any = None) -> Dict[str, Any]:
        gate = self.find(skill)
        if what == "proposals":
            program = _text(program, "program", MAX_PROGRAM)
        if not gate.busy.acquire(blocking=False):
            raise Refusal(429, "the skill is busy with another request")
        try:
            if what == "proposals":
                return gate.propose(self.pantheon, program)
            return gate.end({"close": "closed", "withdraw": "withdrawn"}[what])
        except Unavailable as exc:
            raise Refusal(503, "%s; this used no proposal" % exc) from exc
        finally:
            gate.busy.release()

    def use(self, skill: str, text: Any) -> Dict[str, Any]:
        gate = self.find(skill)
        try:
            return gate.use(self.pantheon, _text(text, "input", MAX_USE_INPUT, 0))
        except Unavailable as exc:
            raise Refusal(503, str(exc)) from exc
