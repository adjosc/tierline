"""7. Supplier material certificate check.

Reads a mill test report / certificate of conformance (text from a PDF or pasted),
pulls grade, heat number, chemistry, mechanical results and country of melt, and
checks them against the purchase order and the grade limits in
rules/materials/specs.json. A person accepts or rejects the lot.
"""

from __future__ import annotations

import re

from ..checks import Finding
from .base import NO_INVENT, InputError, finish, load_rules, md_table, num, require

KEY, RANK, TITLE = "cert_check", 7, "Material certificate check"
DESCRIPTION = "Checks mill certs against the PO and grade limits: heat, grade, chemistry, mechanicals, melt country."
SCHEMA = {"cert_text!": "str",
          "po!": {"number": "str", "grade!": "str", "heat": "str", "mechanical_min": {"__map__": "num"},
                  "require_melt_country": ["str"]}}

ELEMENTS = ("C", "Mn", "P", "S", "Si", "Cr", "Ni", "Mo", "Cu", "Fe", "Mg", "Zn", "Ti", "V", "Al", "N", "B", "Nb")
NAMES = {"carbon": "C", "manganese": "Mn", "phosphorus": "P", "sulfur": "S", "sulphur": "S", "silicon": "Si",
         "chromium": "Cr", "nickel": "Ni", "molybdenum": "Mo", "copper": "Cu", "iron": "Fe", "magnesium": "Mg",
         "zinc": "Zn", "titanium": "Ti", "vanadium": "V", "aluminum": "Al"}
NUMBER = r"(\d*\.\d+|\d+)"


def parse_cert(text: str) -> dict:
    t = text or ""
    out: dict = {"chemistry": {}, "mechanical": {}}
    m = re.search(r"heat\s*(?:no\.?|number|#)?\s*[:#]?\s*([A-Z0-9][A-Z0-9\-]{2,})", t, re.I)
    if m:
        out["heat"] = m.group(1)
    lines = t.splitlines()
    for i, line in enumerate(lines):  # table form: a header row of element symbols, then a row of values
        toks = re.split(r"[\s|,;]+", line.strip())
        syms = [x for x in toks if x in ELEMENTS]
        if len(syms) >= 3 and len(syms) >= len(toks) - 2 and i + 1 < len(lines):
            vals = re.findall(NUMBER, lines[i + 1])
            if len(vals) >= len(syms):
                vals = vals[-len(syms):]
                for s, v in zip(syms, vals):
                    out["chemistry"][s] = float(v)
    for name, sym in NAMES.items():  # "Carbon: 0.18" form
        m = re.search(name + r"\s*(?:\(\w+\))?\s*[:=]?\s*" + NUMBER, t, re.I)
        if m and sym not in out["chemistry"]:
            out["chemistry"][sym] = float(m.group(1))
    for key, pat in (("tensile_ksi", r"(?:tensile|uts)"), ("yield_ksi", r"yield"), ):
        m = re.search(pat + r"[^\d\n]{0,25}" + NUMBER + r"\s*(ksi|psi|mpa)?", t, re.I)
        if m:
            v, unit = float(m.group(1)), (m.group(2) or "ksi").lower()
            out["mechanical"][key] = round(v / 1000 if unit == "psi" else v * 0.145038 if unit == "mpa" else v, 2)
    m = re.search(r"elong\w*[^\d\n]{0,25}" + NUMBER, t, re.I)
    if m:
        out["mechanical"]["elongation_pct"] = float(m.group(1))
    m = re.search(r"hardness[^\d\n]{0,20}" + NUMBER, t, re.I)
    if m:
        out["mechanical"]["hardness"] = float(m.group(1))
    m = re.search(r"(?:melted\s+(?:and\s+manufactured\s+)?in|country\s+of\s+(?:melt|origin)|melt\s+country)\s*[:\-]?\s*([A-Za-z][A-Za-z .]+)", t, re.I)
    if m:
        out["melt_country"] = m.group(1).strip().rstrip(".")
    out["certified"] = bool(re.search(r"certif(?:y|ied|ies)|conform", t, re.I))
    return out


def _grade(text: str, grades: dict) -> str | None:
    low = (text or "").lower()
    for name, g in sorted(grades.items(), key=lambda kv: -max(len(a) for a in kv[1]["aliases"])):
        for a in sorted(g["aliases"], key=len, reverse=True):
            if re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", low):
                return name
    return None


def run(data: dict, cfg, llm):
    require(data, "cert_text", "po")
    po = data["po"]
    specs = load_rules(cfg, "materials", "specs.json").get("grades", {})
    cert = parse_cert(data["cert_text"])
    findings: list[Finding] = []
    po_grade = _grade(po.get("grade", ""), specs)
    cert_grade = _grade(data["cert_text"], specs)
    cert["grade"] = cert_grade
    if not po_grade:
        raise InputError(f"PO grade '{po.get('grade')}' is not in rules/materials/specs.json")
    if cert_grade != po_grade:
        findings.append(Finding("GRADE_MISMATCH", "error", "grade", f"Cert grade {cert_grade or 'not found'} does not match PO grade {po_grade}."))
    if po.get("heat"):
        if not cert.get("heat"):
            findings.append(Finding("HEAT_MISSING", "error", "heat", "No heat number on the cert."))
        elif cert["heat"].upper() != str(po["heat"]).upper():
            findings.append(Finding("HEAT_MISMATCH", "error", "heat", f"Cert heat {cert['heat']} does not match material tag / PO heat {po['heat']}."))
    elif not cert.get("heat"):
        findings.append(Finding("HEAT_MISSING", "warning", "heat", "No heat number found; traceability cannot be confirmed."))

    rows = []
    for el, (lo, hi) in specs[po_grade]["chemistry"].items():
        v = cert["chemistry"].get(el)
        if v is None:
            findings.append(Finding("CHEM_MISSING", "warning", el, f"{el} not reported on the cert (spec {lo or '-'} to {hi or '-'})."))
            rows.append([el, "-", lo, hi, "missing"])
            continue
        ok = (lo is None or v >= lo) and (hi is None or v <= hi)
        rows.append([el, v, lo, hi, "ok" if ok else "OUT"])
        if not ok:
            findings.append(Finding("CHEM_OUT_OF_SPEC", "error", el, f"{el} = {v}% is outside {lo or '-'} to {hi or '-'}%."))
    for key, minimum in (po.get("mechanical_min") or {}).items():
        v = cert["mechanical"].get(key)
        if v is None:
            findings.append(Finding("MECH_MISSING", "warning", key, f"{key} not reported (PO minimum {minimum})."))
        elif v < num(minimum, 0):
            findings.append(Finding("MECH_BELOW_MIN", "error", key, f"{key} = {v} is below the PO minimum {minimum}."))
    if not cert.get("melt_country"):
        findings.append(Finding("MELT_COUNTRY_MISSING", "warning", "origin",
                                "Country of melt not stated. Needed for DFARS / USMCA steel origin questions."))
    elif po.get("require_melt_country") and cert["melt_country"].lower() not in [c.lower() for c in po["require_melt_country"]]:
        findings.append(Finding("MELT_COUNTRY_NOT_ALLOWED", "error", "origin", f"Melted in {cert['melt_country']}; PO requires {po['require_melt_country']}."))
    if not cert["certified"]:
        findings.append(Finding("NO_CERT_STATEMENT", "warning", "cert", "No certification / conformance statement found."))

    verdict = "reject" if any(f.severity == "error" for f in findings) else "accept with review" if findings else "accept"
    outputs = {"parsed": cert, "po_grade": po_grade, "chemistry_table": rows, "verdict": verdict}
    draft = "\n".join([
        f"# Receiving inspection: material cert for PO {po.get('number', '[PO]')}",
        f"Grade {po_grade} | Heat {cert.get('heat', '[none]')} | Melted in {cert.get('melt_country', '[not stated]')}",
        f"Recommended disposition: **{verdict}** (inspector decides)", "",
        md_table(["Element", "Cert %", "Min", "Max", "Result"], [[r[0], r[1], r[2] if r[2] is not None else "-", r[3] if r[3] is not None else "-", r[4]] for r in rows]),
        "", *[f"- {f.message}" for f in findings],
    ])
    system = "You write a short receiving-inspection note about a material certificate." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
