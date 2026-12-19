"""6. Engineering change impact analysis.

Compares the characteristics on the old and new drawing revision, then finds every
document that references a changed characteristic (PFMEA, control plan, work
instructions, gage list, inspection plans). Flags new characteristics with no
control, special characteristics added or changed, tightened tolerances whose gage
no longer meets the 10:1 resolution rule, and the PPAP resubmission it triggers.
"""

from __future__ import annotations

import re

from ..checks import Finding
from .base import NO_INVENT, finish, md_table, num, require

KEY, RANK, TITLE = "eco_impact", 6, "Engineering change impact"
DESCRIPTION = "Lists every document, gage and PPAP element a drawing change touches, with tasks and owners."
CHAR = {"id!": "str", "description": "str", "nominal": "num", "tol_plus": "num", "tol_minus": "num",
        "lsl": "num", "usl": "num", "special": "str"}
SCHEMA = {"part_number": "str", "old_rev": "str", "new_rev": "str",
          "old_characteristics!": [CHAR], "new_characteristics!": [CHAR],
          "documents": [{"name": "str", "type": "str", "text": "str"}],
          "gages": [{"id": "str", "type": "str", "resolution": "num[0,1000000]", "characteristics": ["str"]}]}

OWNER = {"pfmea": "Quality / process engineer", "control_plan": "Quality engineer",
         "work_instruction": "Production supervisor", "gage_list": "Metrology", "inspection_plan": "Quality inspector",
         "pfd": "Process engineer", "other": "Document owner"}


def _limits(c: dict) -> tuple[float | None, float | None]:
    if c.get("lsl") is not None or c.get("usl") is not None:
        return num(c.get("lsl")), num(c.get("usl"))
    nom = num(c.get("nominal"))
    if nom is None:
        return None, None
    return nom - abs(num(c.get("tol_minus"), 0)), nom + abs(num(c.get("tol_plus"), 0))


def _refs(doc_text: str, char: dict) -> bool:
    cid = str(char.get("id", ""))
    if cid and re.search(r"(?<![A-Za-z0-9])#?" + re.escape(cid) + r"(?![A-Za-z0-9])", doc_text):
        return True
    desc = (char.get("description") or "").lower()
    return bool(desc) and desc in doc_text.lower()


def run(data: dict, cfg, llm):
    require(data, "old_characteristics", "new_characteristics")
    old = {str(c["id"]): c for c in data["old_characteristics"]}
    new = {str(c["id"]): c for c in data["new_characteristics"]}
    docs = data.get("documents") or []
    gages = data.get("gages") or []
    findings: list[Finding] = []
    changed, tasks = [], []

    for label, chars in (("old", old), ("new", new)):
        for cid, c in chars.items():
            lo, hi = _limits(c)
            if lo is not None and hi is not None and lo > hi:
                findings.append(Finding("LIMITS_INVALID", "error", cid,
                                        f"{label} rev characteristic {cid}: lower limit {lo} is above upper limit {hi}."))
    for cid, c in new.items():
        o = old.get(cid)
        if not o:
            changed.append({"id": cid, "change": "added", "description": c.get("description"), "special": c.get("special", "")})
            continue
        lo, hi = _limits(o)
        ln, hn = _limits(c)
        diffs = []
        if (lo, hi) != (ln, hn):
            diffs.append(f"limits {lo}-{hi} -> {ln}-{hn}")
        if (o.get("special") or "") != (c.get("special") or ""):
            diffs.append(f"special '{o.get('special') or 'none'}' -> '{c.get('special') or 'none'}'")
        if (o.get("description") or "") != (c.get("description") or ""):
            diffs.append("description changed")
        if diffs:
            tightened = None not in (lo, hi, ln, hn) and (hn - ln) < (hi - lo)
            changed.append({"id": cid, "change": "; ".join(diffs), "description": c.get("description"),
                            "special": c.get("special", ""), "tightened": tightened, "new_width": None if None in (ln, hn) else hn - ln})
    for cid, o in old.items():
        if cid not in new:
            changed.append({"id": cid, "change": "removed", "description": o.get("description"), "special": o.get("special", "")})

    for ch in changed:
        char = new.get(ch["id"]) or old.get(ch["id"])
        hit = [d for d in docs if _refs(d.get("text", ""), char)]
        for d in hit:
            tasks.append({"characteristic": ch["id"], "document": d.get("name"), "type": d.get("type", "other"),
                          "action": "remove reference" if ch["change"] == "removed" else "update",
                          "owner": OWNER.get(d.get("type", "other"), "Document owner")})
        if ch["change"] != "removed":
            for needed in ("pfmea", "control_plan"):
                if not any(d.get("type") == needed for d in hit) and any(d.get("type") == needed for d in docs):
                    sev = "error" if ch["change"] == "added" or ch.get("special") else "warning"
                    findings.append(Finding("NOT_IN_" + needed.upper(), sev, ch["id"],
                                            f"Characteristic {ch['id']} ({ch.get('description')}) is {ch['change']} but not referenced in the {needed.replace('_', ' ')}.",
                                            "Add it with a control method and reaction plan."))
                    tasks.append({"characteristic": ch["id"], "document": f"[{needed}]", "type": needed,
                                  "action": "add", "owner": OWNER[needed]})
        if ch.get("special") or (old.get(ch["id"], {}).get("special")):
            findings.append(Finding("SPECIAL_CHAR_CHANGE", "error", ch["id"],
                                    f"Special characteristic {ch['id']} affected ({ch['change']}).",
                                    "Customer notification and PPAP resubmission are normally required."))
        if ch.get("tightened"):
            for g in gages:
                if ch["id"] in [str(x) for x in g.get("characteristics", [])]:
                    res = num(g.get("resolution"))
                    if res is not None and ch["new_width"] and res > ch["new_width"] / 10:
                        findings.append(Finding("GAGE_RESOLUTION", "warning", ch["id"],
                                                f"Gage {g.get('id')} resolution {res} is coarser than 1/10 of the new tolerance width ({ch['new_width'] / 10:.4g}).",
                                                "Pick a finer gage and repeat the gage R&R."))
                    findings.append(Finding("MSA_RECHECK", "info", ch["id"], f"Re-run MSA for gage {g.get('id')} against the tighter tolerance."))

    if changed:
        findings.append(Finding("PPAP_RESUBMIT", "warning", "package",
                                f"{len(changed)} characteristic(s) changed between rev {data.get('old_rev', '?')} and {data.get('new_rev', '?')}. "
                                "Confirm PPAP resubmission level with the customer.",
                                "Elements usually affected: design records, eng. change docs, PFMEA, control plan, dimensional, MSA."))
    else:
        findings.append(Finding("NO_CHARACTERISTIC_CHANGE", "info", "package", "No characteristic changes found."))

    outputs = {"changed": changed, "tasks": tasks}
    draft = "\n".join([
        f"# Engineering change impact: {data.get('part_number', '[part]')} rev {data.get('old_rev', '?')} -> {data.get('new_rev', '?')}",
        "", "## Changed characteristics",
        md_table(["Char", "Description", "Change", "Special"], [[c["id"], c.get("description"), c["change"], c.get("special") or ""] for c in changed]) if changed else "None.",
        "", "## Tasks", md_table(["Char", "Document", "Action", "Owner"], [[t["characteristic"], t["document"], t["action"], t["owner"]] for t in tasks]) if tasks else "None.",
        "", "Do not run production to the new revision until the PFMEA, control plan and gages are updated and the customer has approved the PPAP.",
    ])
    system = "You write a concise engineering change impact summary for a supplier's launch team." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
