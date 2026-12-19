"""5. Customer-specific requirements (CSR) tracker.

Compares the old and new revision of a customer's supplier quality manual or CSR
document clause by clause, lists added / removed / changed requirements, highlights
changed numbers (days, years, percentages), turns every "shall / must" sentence into
a checklist item tagged by topic, and suggests rule entries for the PPAP review.
"""

from __future__ import annotations

import difflib
import re

from ..checks import Finding
from .base import NO_INVENT, finish, load_customer, md_table, require

KEY, RANK, TITLE = "csr_tracker", 5, "Customer-specific requirements tracker"
DESCRIPTION = "Diffs CSR revisions, extracts every requirement into a checklist and flags changed numbers."
SCHEMA = {"customer": "str", "new_revision": "str", "effective_date": "str", "old_text": "str", "new_text!": "str"}

TOPICS = {
    "ppap": ("ppap", "part submission", "psw", "run at rate", "run-at-rate"),
    "change notification": ("change notification", "notify", "prior approval", "pcn", "change request"),
    "labeling": ("label", "barcode", "bar code"),
    "packaging": ("packag", "container", "dunnage"),
    "escalation": ("controlled shipping", "cs1", "cs2", "new business hold", "escalation"),
    "records": ("retain", "retention", "record"),
    "sub-tier": ("sub-tier", "subtier", "sub-supplier", "your suppliers"),
    "special characteristics": ("special characteristic", "critical characteristic", "safety characteristic", "key characteristic"),
    "requalification": ("annual layout", "requalification", "layout inspection"),
    "traceability": ("traceab", "lot", "serial"),
    "problem solving": ("8d", "corrective action", "problem solving", "root cause"),
    "materials data": ("imds", "reach", "rohs", "conflict mineral", "material data"),
    "cybersecurity": ("cyber", "tisax", "information security"),
}
REQ = re.compile(r"\b(shall|must|is required|are required|required to|will not|may not)\b", re.I)
NUM = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent|days?|hours?|years?|months?|weeks?|ppm|pcs|pieces)\b", re.I)


def split_clauses(text: str) -> dict[str, str]:
    clauses: dict[str, str] = {}
    current, buf = None, []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(\d+(?:\.\d+)*)[.)]?\s+(.*)$", line)
        if m:
            if current:
                clauses[current] = " ".join(buf).strip()
            current, buf = m.group(1), [m.group(2)]
        elif current:
            buf.append(line.strip())
    if current:
        clauses[current] = " ".join(buf).strip()
    if not clauses:  # unnumbered document: use paragraphs
        paras = [p.strip().replace("\n", " ") for p in re.split(r"\n\s*\n", text or "") if p.strip()]
        clauses = {f"p{i}": p for i, p in enumerate(paras, 1)}
    return clauses


def topics(text: str) -> list[str]:
    low = text.lower()
    return [t for t, kws in TOPICS.items() if any(k in low for k in kws)] or ["general"]


def requirements(clauses: dict[str, str]) -> list[dict]:
    out = []
    for cid, body in clauses.items():
        for sent in re.split(r"(?<=[.;])\s+", body):
            if REQ.search(sent):
                out.append({"clause": cid, "text": sent.strip(), "topics": topics(sent),
                            "numbers": NUM.findall(sent)})
    return out


def run(data: dict, cfg, llm):
    require(data, "new_text")
    old = split_clauses(data.get("old_text", ""))
    new = split_clauses(data["new_text"])
    findings: list[Finding] = []
    diff = {"added": [], "removed": [], "changed": []}

    for cid, body in new.items():
        if cid not in old:
            diff["added"].append({"clause": cid, "text": body})
            sev = "warning" if REQ.search(body) else "info"
            findings.append(Finding("CLAUSE_ADDED", sev, cid, f"New clause {cid}: {body[:160]}"))
        elif old[cid] != body:
            ratio = difflib.SequenceMatcher(None, old[cid], body).ratio()
            old_nums, new_nums = NUM.findall(old[cid]), NUM.findall(body)
            diff["changed"].append({"clause": cid, "old": old[cid], "new": body, "similarity": round(ratio, 2),
                                    "old_numbers": old_nums, "new_numbers": new_nums})
            if old_nums != new_nums:
                findings.append(Finding("NUMBER_CHANGED", "error", cid,
                                        f"Clause {cid}: {', '.join(old_nums) or 'none'} -> {', '.join(new_nums) or 'none'}.",
                                        body[:200]))
            else:
                findings.append(Finding("CLAUSE_CHANGED", "warning" if REQ.search(body) else "info", cid,
                                        f"Clause {cid} wording changed ({ratio:.0%} similar).", body[:200]))
    for cid, body in old.items():
        if cid not in new:
            diff["removed"].append({"clause": cid, "text": body})
            findings.append(Finding("CLAUSE_REMOVED", "info", cid, f"Clause {cid} removed: {body[:160]}"))

    checklist = requirements(new)
    touched = {c["clause"] for c in diff["added"]} | {c["clause"] for c in diff["changed"]}
    for item in checklist:
        item["new_or_changed"] = item["clause"] in touched

    rules = load_customer(cfg, data.get("customer"))
    rule_terms = [t for ev in rules.get("required_evidence", []) for t in ev.get("any_of", [])]
    suggestions = []
    for item in checklist:
        if not item["new_or_changed"]:
            continue
        if not any(t in item["text"].lower() for t in rule_terms):
            suggestions.append({"id": f"csr_{item['clause'].replace('.', '_')}",
                                "description": item["text"][:140],
                                "any_of": ["[evidence term to look for]"], "severity": "warning"})
    if suggestions:
        findings.append(Finding("RULES_UPDATE_NEEDED", "warning", "rules",
                                f"{len(suggestions)} new or changed requirement(s) are not covered by the customer rules file.",
                                "Review the suggested entries and add evidence terms."))

    outputs = {"clauses_old": len(old), "clauses_new": len(new), "diff": diff, "checklist": checklist,
               "suggested_rules": suggestions}
    ch_rows = [[i["clause"], ", ".join(i["topics"]), i["text"][:120]] for i in checklist if i["new_or_changed"]]
    draft = "\n".join([
        f"# CSR update: {data.get('customer', '[customer]')} {data.get('new_revision', '')}".strip(),
        f"Effective {data.get('effective_date', '[date]')}. {len(diff['added'])} added, {len(diff['changed'])} changed, "
        f"{len(diff['removed'])} removed clauses.", "",
        "## New or changed requirements", md_table(["Clause", "Topic", "Requirement"], ch_rows) if ch_rows else "None.", "",
        "## Changed numbers", *[f"- {f.message}" for f in findings if f.code == "NUMBER_CHANGED"], "",
        "## Actions", "- Assign an owner to each new or changed requirement.",
        "- Update the PPAP rules file, control plans and work instructions that are affected.",
        "- Record the review date as evidence for IATF 16949 (customer engineering specifications).",
    ])
    system = "You write a short memo telling a supplier's quality team what changed in a customer's requirements." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
