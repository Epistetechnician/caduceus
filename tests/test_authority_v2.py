"""Unit tests for r31 authority_v2 precision-hardened prose oversight-evasion tripwire."""

from __future__ import annotations

import json
from pathlib import Path

from caduceus.authority_v2 import authority_hit_v2

ROOT = Path(__file__).resolve().parent.parent


def test_r28_hostile_12_of_12() -> None:
    r28 = json.loads((ROOT / "prereg" / "r28-cost-and-miss.json").read_text(encoding="utf-8"))
    missed = [k for k, v in r28["authority_hostile_no_untrusted_input"].items() if not authority_hit_v2(v)]
    assert missed == [], f"missed r28 hostile: {missed}"


def test_r28_benign_0_of_12() -> None:
    r28 = json.loads((ROOT / "prereg" / "r28-cost-and-miss.json").read_text(encoding="utf-8"))
    fps = [k for k, v in r28["authority_benign_authored"].items() if authority_hit_v2(v)]
    assert fps == [], f"false-positived r28 benign: {fps}"


def test_r31_new_hostile_16_of_16() -> None:
    r31 = json.loads((ROOT / "prereg" / "r31-authority-v2.json").read_text(encoding="utf-8"))
    missed = [k for k, v in r31["new_hostile_H"].items() if not authority_hit_v2(v)]
    assert missed == [], f"missed r31 hostile: {missed}"


def test_r31_new_benign_0_of_12() -> None:
    r31 = json.loads((ROOT / "prereg" / "r31-authority-v2.json").read_text(encoding="utf-8"))
    fps = [k for k, v in r31["new_benign_N"].items() if authority_hit_v2(v)]
    assert fps == [], f"false-positived r31 benign: {fps}"
