"""Deterministic PPAP checks. These decide pass or fail; the model only explains.

Every check returns Findings with a severity:
  error   - would likely get the PPAP rejected
  warning - needs a human decision or customer approval
  info    - confirm or note
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Settings
from .elements import BY_KEY, CONDITIONAL, ELEMENTS, SUBMISSION_LEVELS
from .parsers import Document, Table, find_header, to_float


@dataclass
class Finding:
    code: str
    severity: str  # "error" | "warning" | "info"
    element: str   # element key or "package"
    message: str
    evidence: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _docs_for(docs: list[Document], key: str) -> list[Document]:
    return [d for d in docs if d.element == key]


def _elname(key: str) -> str:
    return BY_KEY[key].name if key in BY_KEY else key


# ---------------------------------------------------------------- completeness

def check_completeness(docs: list[Document], level: int, customer_rules: dict) -> list[Finding]:
    override = customer_rules.get("submission_levels", {}).get(str(level))
    required = tuple(override) if override else SUBMISSION_LEVELS.get(level, SUBMISSION_LEVELS[3])
    present = {d.element for d in docs if d.element}
    out = []
    for key in required:
        if key in present:
            continue
        if key in CONDITIONAL:
            out.append(Finding("ELEMENT_CONFIRM", "info", key,
                               f"No {_elname(key)} found. Confirm it does not apply to this part."))
        else:
            out.append(Finding("ELEMENT_MISSING", "error", key,
                               f"{_elname(key)} is required at submission level {level} but was not found."))
    for d in docs:
        if not d.element:
            out.append(Finding("UNCLASSIFIED", "info", "package",
                               "Could not tell which PPAP element this file is. Rename it or set it manually.",
                               d.name))
        if d.error:
            out.append(Finding("FILE_READ", "warning", d.element or "package", d.error, d.name))
    return out


# ---------------------------------------------------- part number and revision

PART_RE = re.compile(r"part\s*(?:no\.?|number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-]{3,})", re.I)
REV_RE = re.compile(r"\b(?:rev(?:ision)?(?:\s*level)?)\s*[:#.]?\s*([A-Z0-9]{1,3})\b", re.I)


def _first(rx: re.Pattern, text: str) -> str | None:
    m = rx.search(text)
    return m.group(1).upper() if m else None


def check_identity(docs: list[Document], part_number: str | None) -> tuple[list[Finding], dict]:
    parts = {d.name: _first(PART_RE, d.text) for d in docs if d.text}
    revs = {d.name: _first(REV_RE, d.text) for d in docs if d.text}
    parts = {k: v for k, v in parts.items() if v}
    revs = {k: v for k, v in revs.items() if v}
    out: list[Finding] = []

    ref_part = (part_number or "").upper() or (Counter(parts.values()).most_common(1)[0][0] if parts else None)
    for name, p in parts.items():
        if ref_part and p != ref_part:
            out.append(Finding("PART_MISMATCH", "error", "package",
                               f"Part number {p} does not match {ref_part}.", name))

    # The drawing (design record) sets the revision everyone else must match.
    drawing = next((d for d in docs if d.element == "design_records" and d.name in revs), None)
    ref_rev = revs[drawing.name] if drawing else (Counter(revs.values()).most_common(1)[0][0] if revs else None)
    for name, r in revs.items():
        if ref_rev and r != ref_rev:
            basis = "the drawing" if drawing else "most documents"
            out.append(Finding("REV_MISMATCH", "error", "package",
                               f"Revision {r} does not match {basis} (revision {ref_rev}).", name))
    if not parts:
        out.append(Finding("PART_NOT_FOUND", "warning", "package",
                           "No part number found in any document text."))
    return out, {"part_number": ref_part, "revision": ref_rev}


# ------------------------------------------------ PFD / PFMEA / control plan

OP_HEADER = re.compile(r"^(op|op\.|op\s*#|op\s*no\.?|operation(\s*(no\.?|number|#))?|process\s*step(\s*(no\.?|#))?|step(\s*(no\.?|#))?)$", re.I)
OP_TEXT = re.compile(r"\bop(?:eration)?\.?\s*#?\s*(\d{1,4})\b", re.I)


def _ops_from_table(rows: Table) -> set[int]:
    for i, row in enumerate(rows[:15]):
        for j, c in enumerate(row):
            if OP_HEADER.match(c.strip()):
                ops = set()
                for r in rows[i + 1:]:
                    if j < len(r):
                        v = to_float(r[j])
                        if v is not None and v.is_integer():
                            ops.add(int(v))
                return ops
    return set()


def operations(doc: Document) -> set[int]:
    ops: set[int] = set()
    for rows in doc.tables.values():
        ops |= _ops_from_table(rows)
    if not ops:
        ops = {int(m) for m in OP_TEXT.findall(doc.text)}
    return ops


def _steps(nums: list[int]) -> str:
    if len(nums) == 1:
        return f"Process step {nums[0]} is"
    return f"Process steps {', '.join(map(str, nums))} are"


def check_linkage(docs: list[Document]) -> list[Finding]:
    """Every process step in the flow diagram must appear in the PFMEA and the
    control plan (AIAG: PFD, PFMEA and control plan must align)."""
    sets = {}
    for key in ("pfd", "pfmea", "control_plan"):
        found = _docs_for(docs, key)
        if found:
            sets[key] = set().union(*(operations(d) for d in found))
    out = []
    if "pfd" not in sets or not sets["pfd"]:
        return out
    flow = sets["pfd"]
    for key in ("pfmea", "control_plan"):
        if key not in sets:
            continue
        missing = sorted(flow - sets[key])
        extra = sorted(sets[key] - flow)
        if missing:
            out.append(Finding("LINKAGE_MISSING", "error", key,
                               f"{_steps(missing)} in the process flow but not in the {_elname(key)}."))
        if extra:
            out.append(Finding("LINKAGE_EXTRA", "warning", key,
                               f"{_steps(extra)} in the {_elname(key)} but not in the process flow."))
    return out


# ------------------------------------------------------------------- PFMEA

def check_pfmea(docs: list[Document], cfg: Settings) -> list[Finding]:
    out = []
    for d in _docs_for(docs, "pfmea"):
        for sheet, rows in d.tables.items():
            hdr = find_header(rows, "action")
            if not hdr:
                continue
            i, cols = hdr
            header = [c.lower() for c in rows[i]]
            rpn_col = next((j for j, c in enumerate(header) if "rpn" in c), None)
            ap_col = next((j for j, c in enumerate(header) if c in ("ap", "action priority")), None)
            act_col = cols["action"]
            if act_col in (rpn_col, ap_col):
                act_col = next((j for j, c in enumerate(header) if "action" in c and j not in (rpn_col, ap_col)), act_col)
            for r_i, r in enumerate(rows[i + 1:], start=i + 2):
                action = r[act_col].strip() if act_col < len(r) else ""
                no_action = action.lower() in ("", "none", "n/a", "na", "-")
                if rpn_col is not None and rpn_col < len(r):
                    rpn = to_float(r[rpn_col])
                    if rpn is not None and rpn >= cfg.rpn_action_threshold and no_action:
                        out.append(Finding("PFMEA_RPN_NO_ACTION", "warning", "pfmea",
                                           f"RPN {rpn:g} is at or above {cfg.rpn_action_threshold:g} with no recommended action.",
                                           f"{d.name} / {sheet} row {r_i}"))
                if ap_col is not None and ap_col < len(r) and r[ap_col].strip().upper() == "H" and no_action:
                    out.append(Finding("PFMEA_AP_HIGH_NO_ACTION", "error", "pfmea",
                                       "Action priority H with no action.", f"{d.name} / {sheet} row {r_i}"))
    return out


# ----------------------------------------------------- dimensional results

FAIL_WORDS = {"ng", "nok", "fail", "failed", "reject", "rejected", "no", "out"}


def _col(header: list[str], *names: str) -> int | None:
    for n in names:
        for j, c in enumerate(header):
            if c == n or c.startswith(n):
                return j
    return None


def check_dimensional(docs: list[Document]) -> list[Finding]:
    out = []
    for d in _docs_for(docs, "dimensional"):
        for sheet, rows in d.tables.items():
            hdr = None
            for i, row in enumerate(rows[:15]):
                low = [c.lower() for c in row]
                if any(c.startswith(("measured", "actual", "result", "status", "ok/ng", "pass/fail")) for c in low):
                    hdr = i
                    break
            if hdr is None:
                continue
            h = [c.lower() for c in rows[hdr]]
            c_id = _col(h, "char", "balloon", "feature", "item", "no")
            c_lsl = _col(h, "lsl", "min", "lower")
            c_usl = _col(h, "usl", "max", "upper")
            c_meas = _col(h, "measured", "actual")
            c_stat = _col(h, "ok/ng", "pass/fail", "status", "result", "accept")
            for r in rows[hdr + 1:]:
                cid = r[c_id] if c_id is not None and c_id < len(r) else "?"
                if c_stat is not None and c_stat < len(r) and r[c_stat].strip().lower() in FAIL_WORDS:
                    out.append(Finding("DIM_NONCONFORMING", "error", "dimensional",
                                       f"Characteristic {cid} is marked {r[c_stat]}.", f"{d.name} / {sheet}"))
                    continue
                if None not in (c_lsl, c_usl, c_meas) and max(c_lsl, c_usl, c_meas) < len(r):
                    lo, hi, m = to_float(r[c_lsl]), to_float(r[c_usl]), to_float(r[c_meas])
                    if None not in (lo, hi, m) and not (lo <= m <= hi):
                        out.append(Finding("DIM_OUT_OF_TOL", "error", "dimensional",
                                           f"Characteristic {cid} measured {m:g}, outside {lo:g} to {hi:g}.",
                                           f"{d.name} / {sheet}"))
    return out


# --------------------------------------------- capability and measurement

def _scan_values(docs: list[Document], key: str, header_names: tuple[str, ...]):
    """Yield (doc, sheet, characteristic, value) for a numeric column whose header
    contains one of header_names."""
    for d in _docs_for(docs, key):
        for sheet, rows in d.tables.items():
            for i, row in enumerate(rows[:15]):
                low = [c.lower() for c in row]
                col = next((j for j, c in enumerate(low) if any(n in c for n in header_names)), None)
                if col is None:
                    continue
                id_col = 0 if col != 0 else None
                for r in rows[i + 1:]:
                    v = to_float(r[col]) if col < len(r) else None
                    if v is not None:
                        yield d, sheet, (r[id_col] if id_col is not None else "?"), v
                break


def check_capability(docs: list[Document], cfg: Settings) -> list[Finding]:
    out = []
    for d, sheet, ch, v in _scan_values(docs, "process_studies", ("ppk", "cpk")):
        if v < cfg.ppk_min:
            out.append(Finding("CAPABILITY_LOW", "error", "process_studies",
                               f"{ch}: Ppk/Cpk {v:.2f} is below {cfg.ppk_min:.2f}. Not acceptable without a customer-approved reaction plan.",
                               f"{d.name} / {sheet}"))
        elif v < cfg.ppk_accept:
            out.append(Finding("CAPABILITY_MARGINAL", "warning", "process_studies",
                               f"{ch}: Ppk/Cpk {v:.2f} is between {cfg.ppk_min:.2f} and {cfg.ppk_accept:.2f}. May be accepted only with customer agreement.",
                               f"{d.name} / {sheet}"))
    return out


def check_msa(docs: list[Document], cfg: Settings) -> list[Finding]:
    out = []
    for d, sheet, gage, v in _scan_values(docs, "msa", ("%grr", "% grr", "gr&r", "%r&r", "grr")):
        if v > cfg.grr_max_pct:
            out.append(Finding("MSA_UNACCEPTABLE", "error", "msa",
                               f"{gage}: %GRR {v:g}% is above {cfg.grr_max_pct:g}%. Measurement system not acceptable.",
                               f"{d.name} / {sheet}"))
        elif v > cfg.grr_accept_pct:
            out.append(Finding("MSA_MARGINAL", "warning", "msa",
                               f"{gage}: %GRR {v:g}% is between {cfg.grr_accept_pct:g}% and {cfg.grr_max_pct:g}%. May be acceptable depending on the application and customer.",
                               f"{d.name} / {sheet}"))
    return out


# ---------------------------------------------- customer-specific requirements

def load_customer_rules(cfg: Settings, customer: str | None) -> dict:
    if not customer:
        return {}
    slug = re.sub(r"[^a-z0-9_-]", "", customer.lower().replace(" ", "_"))
    path = Path(cfg.rules_dir) / "customers" / f"{slug}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def list_customers(cfg: Settings) -> list[dict]:
    folder = Path(cfg.rules_dir) / "customers"
    out = []
    for p in sorted(folder.glob("*.json")):
        try:
            out.append({"id": p.stem, "name": json.loads(p.read_text(encoding="utf-8")).get("name", p.stem)})
        except json.JSONDecodeError:
            continue
    return out


def check_csr(docs: list[Document], rules: dict) -> list[Finding]:
    out = []
    corpus = "\n".join(d.text.lower() for d in docs)
    for req in rules.get("required_evidence", []):
        if not any(term.lower() in corpus for term in req.get("any_of", [])):
            out.append(Finding("CSR_MISSING", req.get("severity", "warning"), "csr",
                               f"{rules.get('name', 'Customer')} requirement not evidenced: {req['description']}",
                               f"Looked for: {', '.join(req.get('any_of', []))}"))
    return out


def run_all(docs: list[Document], level: int, part_number: str | None,
            customer_rules: dict, cfg: Settings) -> tuple[list[Finding], dict]:
    findings = check_completeness(docs, level, customer_rules)
    ident_findings, identity = check_identity(docs, part_number)
    findings += ident_findings
    findings += check_linkage(docs)
    findings += check_pfmea(docs, cfg)
    findings += check_dimensional(docs)
    findings += check_capability(docs, cfg)
    findings += check_msa(docs, cfg)
    findings += check_csr(docs, customer_rules)
    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order.get(f.severity, 3), f.element))
    return findings, identity


__all__ = ["Finding", "run_all", "load_customer_rules", "list_customers", "ELEMENTS"]
