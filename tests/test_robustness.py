"""Robustness: no input, however malformed, may crash a module. Bad input must raise InputError
with a message naming the field."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.fuzz_inputs import crashes  # noqa: E402
from tierline.config import settings  # noqa: E402
from tierline.llm import LLM  # noqa: E402
from tierline.modules import InputError, load_sample, run_module  # noqa: E402
from tierline.modules.schema import coerce  # noqa: E402

CFG = replace(settings, llm_provider="none")


def test_fuzzed_inputs_never_crash():
    found = crashes()
    assert not found, "\n".join(f"{k} {label}: {err}" for k, label, err in found[:20])


@pytest.mark.parametrize("data, msg", [
    ({"bom": [{"cost": "abc"}], "part_number": "X", "threshold_pct": 75, "net_cost": 10}, "bom[0].cost must be a number"),
    ({"bom": [{"cost": 1}], "part_number": "X", "threshold_pct": 175, "net_cost": 10}, "threshold_pct must be at most 100"),
    ({"bom": "x", "part_number": "X", "threshold_pct": 75, "net_cost": 10}, "bom[0] must be an object"),
    ({"part_number": "X", "threshold_pct": 75}, "Missing required input: bom"),
])
def test_error_messages_name_the_field(data, msg):
    with pytest.raises(InputError, match=msg.replace("[", r"\[").replace("]", r"\]")):
        run_module("usmca_origin", data, CFG, LLM(CFG))


def test_safe_conversions():
    spec = {"n": "num", "i": "int", "s": "str", "b": "bool", "l": ["str"], "d": "date"}
    out = coerce({"n": "1,250.5", "i": "12", "s": 42, "b": "yes", "l": "one item", "d": "12/31/2026", "extra": 1}, spec)
    assert out["n"] == 1250.5 and out["i"] == 12 and out["s"] == "42" and out["b"] is True
    assert out["l"] == ["one item"] and str(out["d"]) == "2026-12-31" and out["extra"] == 1


def test_none_means_default():
    data = {**load_sample("ppap_prep"), "level": None, "reason": ""}
    r = run_module("ppap_prep", data, CFG, LLM(CFG))
    assert r.outputs["level"] == 3


def test_junk_extracted_from_rfq_is_dropped_not_fatal():
    data = {"today": "2026-12-14", "rfq_text": "P/N ABC-123 Qty: 100\nNeed by 2/31/2027\nStock 4 x 2 x 1 in, 6061"}
    r = run_module("quoting", data, CFG, LLM(CFG))
    assert "EXTRACTED_VALUE_IGNORED" in [f["code"] for f in r.findings]
    assert r.outputs["quantity_breaks"][0]["qty"] == 100


def test_outputs_are_json():
    import json
    for key in ("quoting", "ppap_prep", "eight_d", "iatf_audit"):
        json.dumps(run_module(key, load_sample(key), CFG, LLM(CFG)).to_dict())
