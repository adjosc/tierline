"""Web API and review screen. Run with:  python -m tierline"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import __version__
from .agent import review_package
from .checks import list_customers
from .config import settings
from .llm import LLM
from .modules import BY_KEY as MODULE_BY_KEY, MODULES, InputError, load_sample, run_module
from .modules.tables import records_from_tables
from .parsers import parse_file
from .store import Store

app = FastAPI(title="Tierline", version=__version__)
store = Store(settings)
STATIC = Path(__file__).parent / "static"
MAX_FILE_BYTES = 50 * 1024 * 1024


def _safe_name(name: str) -> str:
    name = Path(name or "file").name
    return re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120] or "file"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status():
    return {"version": __version__, "model": LLM(settings).label, "customers": list_customers(settings)}


@app.post("/api/packages")
async def create_package(
    files: list[UploadFile] = File(...),
    level: int = Form(3),
    customer: str = Form(""),
    part_number: str = Form(""),
):
    if level not in (1, 2, 3, 4, 5):
        raise HTTPException(400, "Submission level must be 1 to 5")
    pkg_id = store.new_id()
    folder = settings.packages_dir / pkg_id
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, f"{f.filename} is larger than 50 MB")
        p = folder / _safe_name(f.filename)
        p.write_bytes(data)
        paths.append(p)
    review = review_package(paths, level=level, customer=customer or None,
                            part_number=part_number or None, cfg=settings)
    store.save(pkg_id, review, level, customer or None)
    return {"id": pkg_id}


@app.get("/api/packages")
def list_packages():
    return store.list()


@app.get("/api/packages/{pkg_id}")
def get_package(pkg_id: str):
    pkg = store.get(pkg_id)
    if not pkg:
        raise HTTPException(404, "Not found")
    return pkg


class Decision(BaseModel):
    decision: str  # "approved" | "rejected"
    note: str = ""


@app.post("/api/packages/{pkg_id}/decision")
def decide(pkg_id: str, body: Decision):
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be 'approved' or 'rejected'")
    if not store.set_decision(pkg_id, body.decision, body.note):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@app.get("/api/packages/{pkg_id}/report.md", response_class=PlainTextResponse)
def report(pkg_id: str):
    pkg = store.get(pkg_id)
    if not pkg:
        raise HTTPException(404, "Not found")
    r = pkg["review"]
    lines = [f"# PPAP review {pkg_id}", "",
             f"- Part number: {r['identity'].get('part_number')}",
             f"- Revision: {r['identity'].get('revision')}",
             f"- Customer: {pkg.get('customer') or 'unspecified'}",
             f"- Submission level: {pkg['level']}",
             f"- Status: {pkg['status']}" + (f" ({pkg['reviewer_note']})" if pkg.get("reviewer_note") else ""),
             f"- Reviewed with: {r['model']}", "", "## Summary", "", r["summary"], "", "## Findings", "",
             "| Severity | Element | Finding | Evidence |", "| --- | --- | --- | --- |"]
    for f in r["findings"]:
        lines.append(f"| {f['severity']} | {f['element']} | {f['message']} | {f['evidence']} |")
    lines += ["", "## Documents", ""]
    for d in r["documents"]:
        lines.append(f"- {d['name']}: {d['element_name'] or 'unclassified'}")
    return "\n".join(lines)


# ------------------------------------------------------------------ modules

@app.get("/tools")
def tools_page():
    return FileResponse(STATIC / "tools.html")


@app.get("/api/modules")
def modules():
    return [{"key": m.key, "rank": m.rank, "title": m.title, "description": m.description} for m in MODULES]


@app.get("/api/modules/{key}/sample")
def module_sample(key: str):
    if key not in MODULE_BY_KEY:
        raise HTTPException(404, "Unknown module")
    try:
        return load_sample(key)
    except InputError as exc:
        raise HTTPException(404, str(exc))


def _run_and_save(key: str, data: dict) -> dict:
    if key not in MODULE_BY_KEY:
        raise HTTPException(404, "Unknown module")
    try:
        result = run_module(key, data, settings).to_dict()
    except InputError as exc:
        raise HTTPException(400, str(exc))
    run_id = store.new_id()
    store.save_run(run_id, key, data, result)
    return {"id": run_id, "result": result}


@app.post("/api/modules/{key}/run")
def module_run(key: str, data: dict):
    return _run_and_save(key, data)


@app.post("/api/modules/{key}/run-files")
async def module_run_files(key: str, files: list[UploadFile] = File(...), field: str = Form(...),
                           inputs: str = Form("{}")):
    """Read uploaded files (PDF, Excel, CSV, text) into one input field.

    Text fields get the files' text, e.g. field=cert_text for a mill cert PDF or
    field=new_text for a CSR manual. List fields (bom, new_characteristics,
    control_plan, documents, history...) get one record per spreadsheet row, with
    columns matched to fields by header name."""
    import json as _json
    import tempfile

    if key not in MODULE_BY_KEY:
        raise HTTPException(404, "Unknown module")
    try:
        data = _json.loads(inputs or "{}")
    except ValueError:
        raise HTTPException(400, "inputs must be JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "inputs must be a JSON object")
    schema = MODULE_BY_KEY[key].schema
    spec = schema.get(field, schema.get(field + "!"))
    if spec is None:
        names = ", ".join(k.rstrip("!") for k in schema)
        raise HTTPException(400, f"'{field}' is not an input of this tool. Inputs: {names}")
    table_mode = isinstance(spec, list) and isinstance(spec[0], dict)
    texts, records = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for f in files:
            raw = await f.read()
            if len(raw) > MAX_FILE_BYTES:
                raise HTTPException(413, f"{f.filename} is larger than 50 MB")
            p = Path(tmp) / _safe_name(f.filename)
            p.write_bytes(raw)
            doc = parse_file(p)
            if doc.error and not (doc.text or doc.tables):
                raise HTTPException(400, f"{f.filename}: {doc.error}")
            if table_mode:
                if not doc.tables:
                    raise HTTPException(400, f"{f.filename}: '{field}' needs a spreadsheet (Excel or CSV)")
                try:
                    records += records_from_tables(doc.tables, spec[0])
                except InputError as exc:
                    raise HTTPException(400, f"{f.filename}: {exc}")
            else:
                texts.append(doc.text)
    data[field] = records if table_mode else "\n\n".join(texts)
    return _run_and_save(key, data)


@app.get("/api/runs")
def runs(module: str | None = None):
    return store.list_runs(module)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    r = store.get_run(run_id)
    if not r:
        raise HTTPException(404, "Not found")
    return r


@app.post("/api/runs/{run_id}/decision")
def run_decision(run_id: str, body: Decision):
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be 'approved' or 'rejected'")
    if not store.set_run_decision(run_id, body.decision, body.note):
        raise HTTPException(404, "Not found")
    return {"ok": True}
