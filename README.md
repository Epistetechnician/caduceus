# Caduceus

[![CI](https://github.com/Epistetechnician/caduceus/actions/workflows/ci.yml/badge.svg)](https://github.com/Epistetechnician/caduceus/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab.svg)
![Claims: LocalDevelopmentEvidenceOnly](https://img.shields.io/badge/claims-LocalDevelopmentEvidenceOnly-orange)

**Verified, fail-closed release governance for [Hermes Agent](https://github.com/NousResearch/hermes-agent) self-improvement.**

Hermes proposes skill changes; a deterministic admission core decides. Every candidate is evaluated against preregistered controls and a sealed holdout, recorded in an append-only RFC 9162 Merkle-anchored ledger, and applied only via single-use expiring capabilities in a sandbox. Anything that fails a gate—or whose instruments disagree—is **rejected or quarantined, never retuned**.

- **Runtime:** Stdlib-only Python 3.9+ (tested on 3.9, 3.13, 3.14) — zero third-party dependencies, no network calls, no model calls in the admission core.
- **Status:** Phase 0–2 substrate, local development only (see [`docs/CLAIMS.md`](docs/CLAIMS.md) and [`docs/PHASES.md`](docs/PHASES.md)).
- **Hermetic test suite:** 59 tests covering canonical encoding, Merkle inclusion/consistency proofs, independent readback verification, admission lanes, sandboxed apply/rollback, and the Hermes plugin hook.

---

## Architecture & Components

| Component | Modules | Purpose |
|---|---|---|
| **Ledger & Proofs** | `caduceus/ledger.py`, `merkle.py`, `witness.py` | Digest-chained JSONL; RFC 9162 inclusion and consistency proofs; external consistency witness |
| **Independent Verifier** | `caduceus/readback.py` | Re-implements canonical encoding and Merkle roots from scratch without importing the writer |
| **Skill Contracts** | `caduceus/contract.py`, `probes.py`, `skills.py` | Visible, held-out, perturbation, and negative probes; tree-digest skill identity |
| **Controls & Statistics** | `caduceus/controls.py`, `protected.py`, `stats.py` | Refactor-equivalence, composition & indispensability controls, retention-at-1.0 gate, seeded bootstrap |
| **Admission Gate** | `caduceus/candidate.py`, `lanes.py`, `admission.py` | 13 deterministic lanes → `accept` / `reject` / `quarantine`; `grants_authority` is always `False` |
| **Refinery** | `caduceus/refinery.py` | Sandbox-only apply with single-use expiring capability, snapshot, apply-time revalidation, and auto-rollback |
| **Hermes Seam** | `plugin/caduceus_governance/`, `audit.py`, `freshness.py` | `pre_tool_call` gate on `skill_manage` (`observe` by default); read-only install inventory; Merkle anchor for Hermes' curator ledger |

The `caduceus_service` package runs this core as a local service that tests real skills in Pantheon's sandbox. See [`docs/SERVICE.md`](docs/SERVICE.md).

### Core Safety Invariants

1. **Models propose; deterministic code decides.** The admission core never calls an LLM and always keeps `grants_authority=False`.
2. **Fail-closed everywhere.** Unknown lanes, malformed ledger lines, or unrun lanes (`NotRun` / `Unavailable`) never pass.
3. **No retuning failed candidates.** A failed preregistered gate closes that candidate identity permanently.
4. **Digests, not secrets.** Ledger entries store content digests and bounded metadata only—never raw payloads, secrets, or floats.
5. **Read-only toward real Hermes homes.** `audit` and `anchor-curator` are strictly read-only; the Refinery refuses to write inside `~/.hermes` or `$HERMES_HOME`.

---

## Quickstart

```sh
# 1. Verify syntax and run all 59 hermetic tests
python3 -m compileall -q caduceus caduceus_service plugin tests
python3 -m unittest discover -s tests -t .

# 2. Run the 7-scenario end-to-end sandbox demo
python3 -m caduceus demo --out /tmp/caduceus-demo

# 3. Independently verify the generated Merkle-anchored ledger
python3 -m caduceus verify-ledger /tmp/caduceus-demo/ledger.jsonl

# 4. Optional: read-only inspection of a real Hermes install
python3 -m caduceus audit --hermes-home ~/.hermes
python3 -m caduceus anchor-curator
```

The `demo` command exercises seven end-to-end sandbox scenarios:
1. Valid refactor accepted and applied
2. Visible-probe overfit rejected on held-out/perturbation probes
3. Disagreeing instruments quarantined
4. Side-effect on a protected skill rejected
5. Stale retention evidence caught at apply time and rolled back automatically
6. Self-signed code patch rejected
7. Replayed single-use capability refused

---

## Installing the Hermes Plugin (Observe Mode)

Copy or symlink `plugin/caduceus_governance/` into `~/.hermes/plugins/` and install the package so the plugin can import `caduceus`:

```sh
pip install -e .
```

- **Default mode (`observe`):** Logs an intent entry (digests and action names only—never skill contents) for each `skill_manage` call and never blocks execution.
- **Enforce mode (`$HERMES_HOME/caduceus/mode.json`):** Blocks mutations lacking an admitted, single-use capability and fails closed on error. **Do not enable `enforce` before reading the unverified items in [`docs/PHASES.md`](docs/PHASES.md).**

---

## Claim Boundary

Claim ceiling: **`LocalDevelopmentEvidenceOnly`** (see [`docs/CLAIMS.md`](docs/CLAIMS.md) for the full contract).

- **Exercised by hermetic tests (local synthetic fixtures only):** RFC 9162 inclusion/consistency proof verification and dual-encoder agreement; fail-closed admission and quarantine behavior; held-out/perturbation detection of visible-overfit synthetic replacements; single-use capability and rollback behavior on sandbox directories; deterministic `skill_manage` decision logic.
- **Not established:** Improvement on real Hermes skills; coverage of autonomous background-review paths (unverified); defense against a hostile same-user process or plaintext tampering without cryptographic signatures; independent verification, security audit, benchmark performance, or production readiness.

---

## Documentation

| Document | Contents |
|---|---|
| [`docs/SERVICE.md`](docs/SERVICE.md) | The skill gate service: requests, how a skill gets in, limits |
| [`docs/PRD.md`](docs/PRD.md) | Design baseline (v2.1) with research and code references |
| [`docs/PRD_AMENDMENTS.md`](docs/PRD_AMENDMENTS.md) | Design changes made after inspecting real Hermes interfaces |
| [`docs/HERMES_INTERFACES.md`](docs/HERMES_INTERFACES.md) | Verified integration facts and open questions |
| [`docs/REAL_HOME_AUDIT.md`](docs/REAL_HOME_AUDIT.md) | First read-only audit of a real Hermes install (counts only) |
| [`docs/PHASES.md`](docs/PHASES.md) | Phase checklist and unverified items |
| [`docs/CLAIMS.md`](docs/CLAIMS.md) | Hard claim ceiling and explicit non-claims |

---

## License

Licensed under [Apache-2.0](LICENSE) (see [NOTICE](NOTICE)). Contains no Hermes source code.
