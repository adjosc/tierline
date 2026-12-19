"""3. 8D corrective action assistant.

Takes a customer complaint and whatever 8D content exists so far, checks it the way
a customer SQE would (deadlines, containment coverage, root-cause depth, escape
point, weak "operator error" causes, PFMEA / control plan updates, read-across),
finds similar past issues, and drafts the 8D report with gaps marked.
"""

from __future__ import annotations

import re
from datetime import timedelta

from ..checks import Finding
from .base import NO_INVENT, finish, load_customer, parse_date, require, similarity, today

KEY, RANK, TITLE = "eight_d", 3, "8D corrective action assistant"
DESCRIPTION = "Checks and drafts 8D reports against deadlines and common customer rejection reasons."
SCHEMA = {
    "customer": "str", "part_number": "str", "today": "date", "completed_steps": ["str"],
    "complaint!": {"number": "str", "received!": "date", "description!": "str", "qty_suspect": "num[0,1000000000]"},
    "eight_d": {"team": ["str"], "problem_statement": "any", "is_is_not": "any", "containment": ["any"],
                "why_occurrence": ["any"], "why_escape": ["any"], "root_cause_occurrence": "any",
                "root_cause_escape": "any", "verification": "any", "prevent_recurrence": ["any"], "closure": "any",
                "corrective_actions": [{"action": "str", "owner": "str", "due": "str", "type": "str"}]},
    "history": [{"id": "str", "part_number": "str", "defect": "str", "root_cause": "str"}],
}

DEFAULT_DEADLINES = {"D3": 1, "D5": 10, "D8": 30}  # calendar days from receipt; override per customer
CONTAINMENT_LOCATIONS = {
    "customer": ("customer", "at customer", "customer plant"),
    "in transit": ("transit", "in-transit", "shipped"),
    "finished goods": ("finished goods", "fg", "warehouse"),
    "work in process": ("wip", "work in process", "work-in-process", "in process"),
    "supplier / raw material": ("supplier", "raw material", "incoming"),
}
WEAK_CAUSES = ("operator error", "human error", "operator mistake", "lack of training", "not trained",
               "carelessness", "operator did not")


def _text(v) -> str:
    if isinstance(v, list):
        return " ".join(_text(x) for x in v)
    if isinstance(v, dict):
        return " ".join(_text(x) for x in v.values())
    return str(v or "")


def run(data: dict, cfg, llm):
    require(data, "complaint")
    c = data["complaint"]
    require(c, "received", "description")
    received = parse_date(c["received"], "complaint.received")
    now = today(data)
    rules = load_customer(cfg, data.get("customer"))
    deadlines = {**DEFAULT_DEADLINES, **rules.get("eight_d_deadlines_days", {})}
    d = data.get("eight_d") or {}
    done = set(data.get("completed_steps") or [])
    findings: list[Finding] = []

    schedule = []
    for step, days in sorted(deadlines.items()):
        due = received + timedelta(days=int(days))
        state = "done" if step in done else ("overdue" if now > due else "open")
        schedule.append({"step": step, "due": str(due), "status": state})
        if state == "overdue":
            findings.append(Finding("STEP_OVERDUE", "error", step, f"{step} was due {due} and is not complete."))
        elif state == "open" and (due - now).days <= 2:
            findings.append(Finding("STEP_DUE_SOON", "warning", step, f"{step} is due {due}."))

    team = d.get("team") or []
    if len(team) < 3:
        findings.append(Finding("D1_TEAM_SMALL", "warning", "D1",
                                "D1 team has fewer than 3 people. Include production, quality and engineering."))
    desc = c.get("description", "")
    if not re.search(r"\d", desc) or not (data.get("part_number") and data["part_number"] in desc + _text(d.get("problem_statement"))):
        findings.append(Finding("D2_VAGUE", "warning", "D2",
                                "Problem statement should name the part number, the defect, how many and where found."))
    if not d.get("is_is_not"):
        findings.append(Finding("D2_NO_IS_IS_NOT", "warning", "D2", "No IS / IS NOT analysis yet."))

    cont = d.get("containment") or []
    cont_text = _text(cont).lower()
    for loc, terms in CONTAINMENT_LOCATIONS.items():
        if not any(t in cont_text for t in terms):
            findings.append(Finding("D3_LOCATION_MISSING", "warning", "D3", f"Containment does not cover {loc}."))
    if cont and not re.search(r"\d+\s*(?:pcs|parts|pieces|suspect|found|rejected|sorted)", cont_text):
        findings.append(Finding("D3_NO_SORT_RESULTS", "warning", "D3", "Containment lists no sort quantities or results."))

    why_occ = d.get("why_occurrence") or []
    why_esc = d.get("why_escape") or []
    if len(why_occ) < 3:
        findings.append(Finding("D4_SHALLOW", "error", "D4",
                                f"Occurrence 5-why has {len(why_occ)} level(s); customers expect the chain to reach a systemic cause."))
    if not (d.get("root_cause_escape") or why_esc):
        findings.append(Finding("D4_NO_ESCAPE", "error", "D4",
                                "No escape root cause: explain why the defect was not detected before shipping."))
    rc = _text([d.get("root_cause_occurrence"), d.get("root_cause_escape")]).lower()
    if any(w in rc for w in WEAK_CAUSES):
        findings.append(Finding("D4_WEAK_CAUSE", "warning", "D4",
                                "Root cause blames the operator or training. Ask why the process allowed the error (error-proofing?)."))

    actions = d.get("corrective_actions") or []
    if not actions:
        findings.append(Finding("D5_NONE", "error", "D5", "No permanent corrective actions listed."))
    for i, a in enumerate(actions, 1):
        if not a.get("owner") or not a.get("due"):
            findings.append(Finding("D5_INCOMPLETE", "warning", "D5", f"Corrective action {i} needs an owner and due date."))
        if a.get("type") not in ("occurrence", "escape"):
            findings.append(Finding("D5_UNLINKED", "info", "D5", f"Corrective action {i}: say whether it fixes occurrence or escape."))
    if actions and not any(a.get("type") == "escape" for a in actions):
        findings.append(Finding("D5_NO_ESCAPE_ACTION", "warning", "D5", "No action addresses the escape point."))
    if actions and not d.get("verification"):
        findings.append(Finding("D6_NO_VERIFICATION", "warning", "D6", "No evidence the actions work (data after implementation)."))

    prev = _text(d.get("prevent_recurrence")).lower()
    for doc in ("pfmea", "control plan"):
        if doc not in prev:
            findings.append(Finding("D7_DOC_NOT_UPDATED", "error", "D7", f"D7 does not mention updating the {doc.upper() if doc == 'pfmea' else doc}."))
    if not any(t in prev for t in ("similar", "read across", "read-across", "other lines", "other parts")):
        findings.append(Finding("D7_NO_READ_ACROSS", "warning", "D7", "No read-across to similar parts or lines."))

    similar = []
    for h in data.get("history") or []:
        s = similarity(desc, h.get("defect", "") + " " + h.get("part_number", ""))
        if s >= 0.2:
            similar.append({**h, "similarity": round(s, 2)})
            findings.append(Finding("SIMILAR_PAST_ISSUE", "warning" if h.get("part_number") == data.get("part_number") else "info",
                                    "history", f"Similar past issue {h.get('id')}: {h.get('defect')} (root cause: {h.get('root_cause')}).",
                                    "Repeat issues are a red flag for customers; explain why the earlier fix did not hold."))

    def block(title, body):
        return f"## {title}\n{body if body else '[to complete]'}\n"

    bullet = lambda items: "\n".join(f"- {_text(x)}" for x in items) if items else ""
    draft = "\n".join([
        f"# 8D report: {data.get('customer', '[customer]')} complaint {c.get('number', '[number]')}",
        f"Part {data.get('part_number', '[part]')} | Received {received} | Suspect qty {c.get('qty_suspect', '[qty]')}", "",
        block("D1 Team", ", ".join(team)),
        block("D2 Problem description", _text(d.get("problem_statement")) or desc),
        block("D3 Containment", bullet(cont)),
        block("D4 Root cause - occurrence", bullet(why_occ) + ("\n**Root cause:** " + _text(d.get("root_cause_occurrence")) if d.get("root_cause_occurrence") else "")),
        block("D4 Root cause - escape", bullet(why_esc) + ("\n**Root cause:** " + _text(d.get("root_cause_escape")) if d.get("root_cause_escape") else "")),
        block("D5 Permanent corrective actions", bullet([f"{a.get('action')} (owner {a.get('owner', '?')}, due {a.get('due', '?')})" for a in actions])),
        block("D6 Implementation and verification", _text(d.get("verification"))),
        block("D7 Prevent recurrence", bullet(d.get("prevent_recurrence") or [])),
        block("D8 Closure and recognition", _text(d.get("closure"))),
    ])
    outputs = {"deadlines": schedule, "similar_issues": similar}
    system = ("You are a supplier quality engineer polishing an 8D report for an automotive customer. "
              "Improve wording and structure only; keep [to complete] markers where content is missing." + NO_INVENT)
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
