# Skill gate service

`caduceus_service` runs the admission core as a small local service. [Pantheon](https://pantheon.shaan4d.xyz) uses it to decide which agent skills are allowed in.

A skill is a Python program that defines `run(text)` and returns text. Its owner writes checks for it, some hidden. An agent offers a program. The service has Pantheon run the program on the checks in a sandbox with no network, then the 13 lanes in `caduceus/admission.py` decide. The service never runs a skill itself.

The network code is in `caduceus_service/`. The `caduceus` package still has none.

## Run it

It needs Python 3.9 or later and `openssl` 3 for Ed25519 signatures.

```sh
CADUCEUS_TOKEN=$(openssl rand -hex 32) CADUCEUS_DIR=/var/lib/caduceus \
  PANTHEON_URL=http://127.0.0.1:8080 PANTHEON_KEY=... python3 -m caduceus_service
```

| Setting | Meaning |
|---|---|
| `CADUCEUS_TOKEN` | Required, at least 32 characters |
| `CADUCEUS_DIR` | Required. The signing key, and every skill with its hidden checks |
| `PANTHEON_URL`, `PANTHEON_KEY` | Required. The key needs the scope `actions:run` |
| `CADUCEUS_ADDR` | Default `127.0.0.1:7460`. Other than loopback is refused |
| `CADUCEUS_OPENSSL` | Default `openssl` |

## Requests

Each needs `Authorization: Bearer <token>`, except `/health`.

| Request | Answer |
|---|---|
| `POST /api/skills` | Opens a gate for one skill. Returns a receipt |
| `GET /api/skills/{id}` | The version in use, the checks that are not hidden, and the tries left |
| `POST /api/skills/{id}/proposals` | `accept`, `reject` or `quarantine`, and a receipt. No reasons |
| `POST /api/skills/{id}/uses` | Runs the version in use on one input |
| `GET /api/skills/{id}/record` | For the owner: every lane, every answer, and the ledger |
| `POST /api/skills/{id}/close` | Takes no more proposals. The version in use stays |
| `POST /api/skills/{id}/withdraw` | Nobody can use the skill again |
| `GET /api/skills/owned/{owner}` | An owner's skills |
| `GET /health` | 200 when every saved skill passed its audit, and the key that signs receipts |

A check is `{"kind": "visible", "input": "Hello World", "value": "hello-world"}`.

- `kind` is `visible`, `held_out`, `perturbation` or `negative`. At least 2, 10, 1 and 1 are needed.
- `expect` is `exact` (the default), `contains` or `not_contains`.
- A `perturbation` also needs `near`, the `id` of the visible check it is a small change of.

## How a skill gets in

1. The service writes the candidate and its prediction to the ledger before running anything.
2. The program runs on every check at once. Then it runs on 8 random checks, each alone, exactly as in real use. This catches a program that behaves only while it is being tested.
3. It must pass every check both ways. It must also beat an empty answer, an echo of the input and noise, and be no worse than the version in use.
4. If it passes but its answers change between the two runs, it is quarantined.

A program that was refused stays refused, even after a restart. Offering it again returns the same answer and uses nothing up. If Pantheon cannot run it, that uses nothing up either.

## Check a record

Write each entry of `ledger` as one line of compact JSON with sorted keys, then run `python3 -m caduceus verify-ledger <file>`. The root must match the `ledger=` part of `last_receipt`.

## What each lane rests on here

- **Retention** covers this skill's own checks. Skills cannot call each other, so one cannot break another.
- **Instrument validity** compares the two ways of running. It is not two different judges.
- **Independent verification** is the second ledger reader, and Pantheon confirming its own receipt.
- **Signature** is not required for a skill. No person reviews the program.

## Limits

- Passing the checks shows only that. A skill can still do something wrong on an input that no check covers.
- Skills are programs that turn text into text. Instructions written for a model cannot be tested here, so they are not accepted.
- A program sees the check inputs while it runs, hidden ones too, though not the expected answers. It has no network, but it can signal through how long it takes.
- Each decision tells the agent a little about the hidden checks. `proposals` caps that.
- Whoever can write to `CADUCEUS_DIR` can also sign with its key. Keep receipts elsewhere, as Pantheon does.
