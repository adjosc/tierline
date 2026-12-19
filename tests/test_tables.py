"""Spreadsheet import: real-world header layouts map into tool inputs."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tierline.config import settings  # noqa: E402
from tierline.modules import InputError, load_sample  # noqa: E402
from tierline.modules.eco_impact import CHAR  # noqa: E402
from tierline.modules.tables import records_from_tables, table_to_records  # noqa: E402
from tierline.modules.usmca_origin import SCHEMA as USMCA  # noqa: E402


def test_bom_with_title_rows_and_odd_headers():
    rows = [["ACME BOM export", "", ""], ["", "", ""],
            ["Item Description", "Unit Cost ($)", "Country of Origin", "Supplier Cert"],
            ["Steel coil", "3.10", "US", "yes"], ["Weld nut", "0.42", "CN", ""], ["", "", "", ""]]
    recs = table_to_records(rows, [k.rstrip("!") for k in USMCA["bom!"][0]])
    assert recs == [{"component": "Steel coil", "cost": "3.10", "origin_country": "US", "supplier_statement_on_file": "yes"},
                    {"component": "Weld nut", "cost": "0.42", "origin_country": "CN"}]


def test_ballooned_characteristics():
    rows = [["Balloon", "Characteristic", "Nominal", "+Tol", "-Tol", "Class"],
            ["C1", "Hole diameter", "10.0", "0.03", "0.03", "SC"]]
    recs = records_from_tables({"Sheet1": rows}, CHAR)
    assert recs[0] == {"id": "C1", "description": "Hole diameter", "nominal": "10.0", "tol_plus": "0.03",
                       "tol_minus": "0.03", "special": "SC"}


def test_no_header_is_a_clear_error():
    with pytest.raises(InputError, match="header row"):
        records_from_tables({"Sheet1": [["1", "2"], ["3", "4"]]}, CHAR)


def test_api_reads_excel_bom(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from openpyxl import Workbook

    import tierline.api as api
    from tierline.store import Store

    cfg = replace(settings, llm_provider="none", data_dir=tmp_path)
    monkeypatch.setattr(api, "settings", cfg)
    monkeypatch.setattr(api, "store", Store(cfg))
    client = TestClient(api.app)

    wb = Workbook()
    ws = wb.active
    ws.append(["Bill of materials - TL-48213-A"])
    ws.append(["Component", "Cost", "Origin", "Originating", "Statement on file"])
    for c in load_sample("usmca_origin")["bom"]:
        ws.append([c["component"], c["cost"], c["origin_country"],
                   {True: "yes", False: "no"}.get(c.get("originating"), ""),
                   {True: "yes", False: "no"}.get(c.get("supplier_statement_on_file"), "")])
    buf = BytesIO()
    wb.save(buf)
    inputs = {k: v for k, v in load_sample("usmca_origin").items() if k != "bom"}
    r = client.post("/api/modules/usmca_origin/run-files",
                    files=[("files", ("bom.xlsx", buf.getvalue()))],
                    data={"field": "bom", "inputs": json.dumps(inputs)})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["outputs"]["rvc_pct"] == pytest.approx(79.27, abs=0.01)

    bad = client.post("/api/modules/usmca_origin/run-files", files=[("files", ("bom.xlsx", buf.getvalue()))],
                      data={"field": "nonsense", "inputs": "{}"})
    assert bad.status_code == 400 and "Inputs:" in bad.json()["detail"]
