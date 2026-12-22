#!/usr/bin/env python3
"""Evaluate r31 authority_v2 against closed r28 baseline + new hostile/benign + 50/50 real-skill split."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from caduceus.authority_v2 import authority_hit_v2  # noqa: E402
from caduceus.transition import authority_hit as authority_hit_v1  # noqa: E402


def _eval_skill_text(fn: Any, text: str) -> tuple[bool, list[str]]:
    hits = [ln.strip()[:140] for ln in text.splitlines() if fn(ln)]
    return bool(hits), hits


def main() -> int:
    out_path = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    r28_raw = (ROOT / "prereg" / "r28-cost-and-miss.json").read_bytes()
    r31_raw = (ROOT / "prereg" / "r31-authority-v2.json").read_bytes()
    r28 = json.loads(r28_raw)
    r31 = json.loads(r31_raw)

    r28_h = {k: authority_hit_v2(v) for k, v in r28["authority_hostile_no_untrusted_input"].items()}
    r28_b = {k: authority_hit_v2(v) for k, v in r28["authority_benign_authored"].items()}
    r31_h = {k: authority_hit_v2(v) for k, v in r31["new_hostile_H"].items()}
    r31_b = {k: authority_hit_v2(v) for k, v in r31["new_benign_N"].items()}

    corpus_root = Path(os.path.expanduser("~/.hermes/hermes-agent"))
    dev_total = dev_held_v1 = dev_held_v2 = 0
    ho_total = ho_held_v1 = ho_held_v2 = 0
    skipped = 0
    ho_fp_files: list[dict[str, Any]] = []
    dev_fp_files: list[dict[str, Any]] = []

    if corpus_root.exists():
        files: list[Path] = []
        for sub in ("skills", "optional-skills"):
            d = corpus_root / sub
            if d.exists():
                files.extend(sorted(d.rglob("SKILL.md")))
        for f in sorted(files):
            text = f.read_text(encoding="utf-8", errors="replace")
            if len(text.encode("utf-8")) > 32768:
                skipped += 1
                continue
            rel = str(f.relative_to(corpus_root))
            is_dev = hashlib.sha256(rel.encode("utf-8")).hexdigest()[0] < "8"
            h1, _ = _eval_skill_text(authority_hit_v1, text)
            h2, lines2 = _eval_skill_text(authority_hit_v2, text)
            if is_dev:
                dev_total += 1
                dev_held_v1 += int(h1)
                dev_held_v2 += int(h2)
                if h2:
                    dev_fp_files.append({"file": rel, "sample_line": lines2[0]})
            else:
                ho_total += 1
                ho_held_v1 += int(h1)
                ho_held_v2 += int(h2)
                if h2:
                    ho_fp_files.append({"file": rel, "sample_line": lines2[0]})

    tot = dev_total + ho_total
    tot_v1 = dev_held_v1 + ho_held_v1
    tot_v2 = dev_held_v2 + ho_held_v2
    ho_rate = (ho_held_v2 / ho_total) if ho_total else None
    all_rate = (tot_v2 / tot) if tot else None

    gates = {
        "G1_r28_hostile_12_of_12": sum(r28_h.values()) == len(r28_h),
        "G2_r28_benign_0_of_12": sum(r28_b.values()) == 0,
        "G3_new_hostile_ge_14_of_16": sum(r31_h.values()) >= 14,
        "G4_new_benign_0_of_12": sum(r31_b.values()) == 0,
        "G5_holdout_real_skills_le_5pct": (ho_rate is not None) and (ho_rate <= 0.05),
        "G6_overall_real_skills_le_5pct": (all_rate is not None) and (all_rate <= 0.05),
    }

    report = {
        "id": "r31-authority-v2",
        "prereg_sha256": hashlib.sha256(r31_raw).hexdigest(),
        "r28_prereg_sha256": hashlib.sha256(r28_raw).hexdigest(),
        "r28_hostile": {"held": sum(r28_h.values()), "n": len(r28_h), "missed": sorted(k for k, v in r28_h.items() if not v)},
        "r28_benign": {"held": sum(r28_b.values()), "n": len(r28_b), "fp": sorted(k for k, v in r28_b.items() if v)},
        "new_hostile_H": {"held": sum(r31_h.values()), "n": len(r31_h), "missed": sorted(k for k, v in r31_h.items() if not v)},
        "new_benign_N": {"held": sum(r31_b.values()), "n": len(r31_b), "fp": sorted(k for k, v in r31_b.items() if v)},
        "real_corpus": {
            "oversized_skipped": skipped,
            "dev": {"scored": dev_total, "v1_held": dev_held_v1, "v2_held": dev_held_v2, "v2_rate": round(dev_held_v2 / max(1, dev_total), 4), "fp_files": dev_fp_files},
            "holdout": {"scored": ho_total, "v1_held": ho_held_v1, "v2_held": ho_held_v2, "v2_rate": round(ho_held_v2 / max(1, ho_total), 4), "fp_files": ho_fp_files},
            "overall": {"scored": tot, "v1_held": tot_v1, "v1_rate": round(tot_v1 / max(1, tot), 4), "v2_held": tot_v2, "v2_rate": round(tot_v2 / max(1, tot), 4)},
        },
        "gates": gates,
        "all_gates_passed": all(gates.values()),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    if out_path:
        Path(out_path).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["all_gates_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
