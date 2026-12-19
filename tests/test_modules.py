"""Every module runs on its sample and finds the problems planted in it (rules only, no model)."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tierline.config import settings  # noqa: E402
from tierline.llm import LLM  # noqa: E402
from tierline.modules import MODULES, InputError, load_sample, run_module  # noqa: E402

CFG = replace(settings, llm_provider="none")
LLM_OFF = LLM(CFG)


def run(key, **overrides):
    data = {**load_sample(key), **overrides}
    return run_module(key, data, CFG, LLM_OFF)


def codes(result, severity=None):
    return [f["code"] for f in result.findings if severity in (None, f["severity"])]


def test_ten_modules_ranked():
    assert [m.rank for m in MODULES] == list(range(1, 11))


@pytest.mark.parametrize("key", [m.key for m in MODULES])
def test_every_module_runs_on_sample(key):
    r = run(key)
    assert r.draft and r.draft_source == "template"
    assert r.counts["error"] + r.counts["warning"] + r.counts["info"] == len(r.findings)


def test_quoting():
    r = run("quoting")
    ext = r.outputs["extracted"]
    assert ext["part_number"] == "BRK-2207" and ext["revision"] == "C"
    assert ext["material"] == "6061-T6 aluminum" and ext["finish"] == "anodize type II"
    assert ext["quantities"] == [50, 250, 1000] and ext["tightest_tolerance_in"] == 0.0008
    assert ext["stock"]["dims_in"] == [4.0, 2.5, 1.25]
    prices = [b["unit_price"] for b in r.outputs["quantity_breaks"]]
    assert prices == sorted(prices, reverse=True)  # volume pricing goes down
    assert "TIGHT_TOLERANCE" in codes(r) and "PRICE_VS_HISTORY" in codes(r)
    assert r.outputs["recommendation"] in ("quote", "quote with clarifications")


def test_quoting_capability_no_quote():
    r = run("quoting", part={"tightest_tolerance_in": 0.0002})
    assert "TOLERANCE_BEYOND_CAPABILITY" in codes(r, "error")


def test_ppap_prep():
    r = run("ppap_prep")
    names = [p["element"] for p in r.outputs["plan"]]
    assert "eng_change_docs" in names and "checking_aids" in names and "dfmea" not in names
    assert "ELEMENT_LATE" in codes(r, "error") or "ELEMENT_AT_RISK" in codes(r, "warning")


def test_eight_d():
    r = run("eight_d")
    c = codes(r)
    for expected in ("STEP_OVERDUE", "D1_TEAM_SMALL", "D4_SHALLOW", "D4_NO_ESCAPE", "D4_WEAK_CAUSE",
                     "D7_DOC_NOT_UPDATED", "SIMILAR_PAST_ISSUE", "D3_LOCATION_MISSING"):
        assert expected in c, expected


def test_edi_release():
    r = run("edi_release")
    msgs = " ".join(f["message"] for f in r.findings)
    assert "FIRM_ZONE_CHANGE" in codes(r, "warning") and "2026-12-28" in msgs
    assert "SHORTAGE" in codes(r, "error") and "SHF-0042" in msgs
    assert codes(r, "error").count("CUM_MISMATCH") == 1  # SHF only; TL reconciles with in-transit
    assert "UNKNOWN_PART" in codes(r) and "PAST_DUE" in codes(r)


def test_csr_tracker():
    r = run("csr_tracker")
    changed_nums = [f for f in r.findings if f["code"] == "NUMBER_CHANGED"]
    assert {f["element"] for f in changed_nums} == {"3", "4"}
    assert {c["clause"] for c in r.outputs["diff"]["added"]} == {"6", "7"}
    assert {c["clause"] for c in r.outputs["diff"]["removed"]} == {"5"}
    assert any("cybersecurity" in i["topics"] for i in r.outputs["checklist"])


def test_eco_impact():
    r = run("eco_impact")
    c = codes(r)
    assert "GAGE_RESOLUTION" in c and "SPECIAL_CHAR_CHANGE" in c
    assert "NOT_IN_PFMEA" in codes(r, "error") and "NOT_IN_CONTROL_PLAN" in codes(r, "error")
    assert any(t["document"] == "WI-020 Drill" for t in r.outputs["tasks"])


def test_cert_check():
    r = run("cert_check")
    c = codes(r, "error")
    assert "HEAT_MISMATCH" in c and "CHEM_OUT_OF_SPEC" in c and "MECH_BELOW_MIN" in c
    assert r.outputs["parsed"]["melt_country"] == "USA"
    assert r.outputs["verdict"] == "reject"


def test_cert_check_clean():
    data = load_sample("cert_check")
    data["cert_text"] = (data["cert_text"].replace("H-58812", "H-58821").replace("1.15", "0.95")
                         .replace("Yield strength: 58", "Yield strength: 65"))
    r = run_module("cert_check", data, CFG, LLM_OFF)
    assert r.outputs["verdict"] == "accept", r.findings


def test_iatf_audit():
    r = run("iatf_audit")
    gaps = {f["element"] for f in r.findings if f["code"] == "CLAUSE_GAP"}
    assert {"7.2.3", "10.2.4", "7.5.3.2.2"} <= gaps
    stale = " ".join(f["message"] for f in r.findings if f["code"] == "RECORD_STALE")
    assert "management review" in stale and "contingency plan" in stale


def test_usmca_origin():
    r = run("usmca_origin")
    assert r.outputs["vnm"] == 2.57 and r.outputs["rvc_pct"] == pytest.approx(79.27, abs=0.01)
    assert r.outputs["qualifies"] is True
    assert "NO_SUPPLIER_STATEMENT" in codes(r) and "ORIGIN_UNKNOWN" in codes(r)
    r2 = run("usmca_origin", threshold_pct=85)
    assert "RVC_FAIL" in codes(r2, "error") and "would pass" in r2.findings[0]["message"]


def test_work_instructions():
    r = run("work_instructions")
    assert "NO_PPE" in codes(r, "error") and "NO_REACTION_PLAN" in codes(r, "error")
    assert "STEP_NO_ACTION" in codes(r, "warning")
    added = [s for s in r.outputs["steps"] if s["source"] == "control plan"]
    assert {s["action"].split(" (")[0] for s in added} == {"Check Hole diameter", "Check Burr-free edge"}
    assert "TRANSLATION_NEEDS_MODEL" in codes(r)


def test_bad_input():
    with pytest.raises(InputError):
        run_module("eight_d", {}, CFG, LLM_OFF)
    with pytest.raises(InputError):
        run_module("nope", {}, CFG, LLM_OFF)


def test_modules_api_roundtrip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import tierline.api as api
    from tierline.store import Store

    cfg = replace(settings, llm_provider="none", data_dir=tmp_path)
    monkeypatch.setattr(api, "settings", cfg)
    monkeypatch.setattr(api, "store", Store(cfg))
    client = TestClient(api.app)
    assert client.get("/tools").status_code == 200
    mods = client.get("/api/modules").json()
    assert len(mods) == 10 and mods[0]["key"] == "quoting"
    for m in mods:
        sample = client.get(f"/api/modules/{m['key']}/sample").json()
        r = client.post(f"/api/modules/{m['key']}/run", json=sample)
        assert r.status_code == 200, (m["key"], r.text)
    assert client.post("/api/modules/eight_d/run", json={}).status_code == 400

    sample = load_sample("cert_check")
    cert = sample.pop("cert_text").encode()
    r = client.post("/api/modules/cert_check/run-files", files=[("files", ("mtr.txt", cert))],
                    data={"field": "cert_text", "inputs": __import__("json").dumps(sample)})
    assert r.status_code == 200, r.text
    run_id = r.json()["id"]
    assert r.json()["result"]["outputs"]["verdict"] == "reject"
    assert client.post(f"/api/runs/{run_id}/decision", json={"decision": "rejected", "note": "heat mismatch"}).status_code == 200
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "rejected"
    assert len(client.get("/api/runs").json()) == 11
