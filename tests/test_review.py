"""End-to-end test on the sample package: every planted problem must be found."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from samples.make_samples import OUT, main as make_samples  # noqa: E402
from tierline.agent import review_package  # noqa: E402
from tierline.config import settings  # noqa: E402
from tierline.llm import LLM  # noqa: E402


@pytest.fixture(scope="module")
def review(tmp_path_factory):
    make_samples()
    cfg = replace(settings, llm_provider="none", data_dir=tmp_path_factory.mktemp("data"))
    files = sorted(OUT.iterdir())
    return review_package(files, level=3, customer="example_oem", cfg=cfg, llm=LLM(cfg))


def codes(review, severity=None):
    return [f["code"] for f in review.findings if severity in (None, f["severity"])]


def test_classifies_every_file(review):
    assert all(d["element"] for d in review.documents), review.documents


def test_identity(review):
    assert review.identity == {"part_number": "TL-48213-A", "revision": "C"}


def test_control_plan_missing_step_40(review):
    msgs = [f["message"] for f in review.findings if f["code"] == "LINKAGE_MISSING"]
    assert any("40" in m and "Control plan" in m for m in msgs)
    assert not any("PFMEA" in m or "Process FMEA" in m for m in msgs)


def test_revision_mismatch(review):
    f = [f for f in review.findings if f["code"] == "REV_MISMATCH"]
    assert len(f) == 1 and f[0]["evidence"] == "Control_Plan.xlsx"


def test_dimension_out_of_tolerance(review):
    assert any("Characteristic 7" in f["message"] for f in review.findings if f["code"] == "DIM_OUT_OF_TOL")


def test_capability(review):
    assert any("Flange angle" in f["message"] for f in review.findings if f["code"] == "CAPABILITY_LOW")
    assert "CAPABILITY_MARGINAL" not in codes(review)


def test_msa_marginal(review):
    assert any("AG-117" in f["message"] for f in review.findings if f["code"] == "MSA_MARGINAL")
    assert "MSA_UNACCEPTABLE" not in codes(review)


def test_pfmea_high_rpn(review):
    assert any("160" in f["message"] for f in review.findings if f["code"] == "PFMEA_RPN_NO_ACTION")


def test_missing_material_results(review):
    missing = [f["element"] for f in review.findings if f["code"] == "ELEMENT_MISSING"]
    assert "material_performance" in missing


def test_customer_rules_satisfied(review):
    assert "CSR_MISSING" not in codes(review)


def test_conditional_elements_are_info_not_errors(review):
    for f in review.findings:
        if f["element"] in ("dfmea", "appearance_approval", "checking_aids"):
            assert f["severity"] == "info"


def test_template_summary_without_model(review):
    assert review.summary_source == "template"
    assert review.summary.startswith("Fix before submitting")


def test_api_roundtrip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    make_samples()
    import tierline.api as api
    from tierline.store import Store

    cfg = replace(settings, llm_provider="none", data_dir=tmp_path)
    monkeypatch.setattr(api, "settings", cfg)
    monkeypatch.setattr(api, "store", Store(cfg))
    client = TestClient(api.app)
    files = [("files", (p.name, p.read_bytes())) for p in sorted(OUT.iterdir())]
    r = client.post("/api/packages", files=files, data={"level": "3", "customer": "example_oem"})
    assert r.status_code == 200, r.text
    pkg_id = r.json()["id"]
    assert client.get(f"/api/packages/{pkg_id}").json()["status"] == "pending_review"
    assert client.post(f"/api/packages/{pkg_id}/decision", json={"decision": "rejected", "note": "fix CP"}).status_code == 200
    assert client.get(f"/api/packages/{pkg_id}").json()["status"] == "rejected"
    assert "PPAP review" in client.get(f"/api/packages/{pkg_id}/report.md").text
