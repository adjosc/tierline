"""Rules files: the shipped ones are valid, broken ones are caught before a tool uses them,
and every result records which rule set produced it."""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tierline import rules_check  # noqa: E402
from tierline.config import settings  # noqa: E402
from tierline.llm import LLM  # noqa: E402
from tierline.modules import InputError, load_sample, run_module  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    shutil.copytree(settings.rules_dir, tmp_path / "rules")
    return replace(settings, llm_provider="none", rules_dir=tmp_path / "rules", data_dir=tmp_path / "data")


def edit(cfg, rel, fn):
    p = cfg.rules_dir / rel
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d), encoding="utf-8")


def test_shipped_rules_are_valid():
    assert rules_check.validate() == {}


def test_bad_rate_blocks_quoting(cfg):
    edit(cfg, "shop.json", lambda d: d["machine_rates_per_hr"].update(cnc_mill_3axis=-85))
    with pytest.raises(InputError, match="cnc_mill_3axis"):
        run_module("quoting", load_sample("quoting"), cfg, LLM(cfg))
    # other tools that don't use shop.json still run
    run_module("eight_d", load_sample("eight_d"), cfg, LLM(cfg))


def test_inverted_chem_range_caught(cfg):
    edit(cfg, "materials/specs.json", lambda d: d["grades"]["AISI 4140"]["chemistry"].update(Cr=[1.1, 0.8]))
    assert "Cr: min 1.1 is above max 0.8" in " ".join(rules_check.validate(cfg)["materials/specs.json"])


def test_broken_json_customer_blocks_only_that_customer(cfg):
    (cfg.rules_dir / "customers" / "acme.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(InputError, match="customers/acme.json"):
        run_module("eight_d", {**load_sample("eight_d"), "customer": "acme"}, cfg, LLM(cfg))
    run_module("eight_d", load_sample("eight_d"), cfg, LLM(cfg))  # example_oem still fine


def test_unknown_element_in_customer_levels(cfg):
    edit(cfg, "customers/example_oem.json", lambda d: d["submission_levels"].update({"2": ["psw", "warrant"]}))
    assert any("warrant" in x for x in rules_check.validate(cfg)["customers/example_oem.json"])


def test_results_record_versions(cfg):
    r1 = run_module("quoting", load_sample("quoting"), cfg, LLM(cfg))
    assert r1.app_version and len(r1.rules_version) == 12
    edit(cfg, "shop.json", lambda d: d.update(margin_pct=30))
    r2 = run_module("quoting", load_sample("quoting"), cfg, LLM(cfg))
    assert r2.rules_version != r1.rules_version
    assert r2.outputs["quantity_breaks"][0]["unit_price"] > r1.outputs["quantity_breaks"][0]["unit_price"]
