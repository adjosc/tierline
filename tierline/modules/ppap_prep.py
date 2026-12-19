"""2. PPAP preparation planner (the review itself is the existing package review).

Given the part, customer, submission level, reason for submission and due date, it
lists every element the package needs, resolves the conditional ones from simple
yes/no answers, back-schedules a start-by date for each, and flags what is late or
at risk. Upload the finished package to the PPAP review screen to check it.
"""

from __future__ import annotations

from datetime import timedelta

from ..checks import Finding
from ..elements import BY_KEY, SUBMISSION_LEVELS
from .base import NO_INVENT, InputError, finish, load_customer, md_table, parse_date, require, today

KEY, RANK, TITLE = "ppap_prep", 2, "PPAP preparation planner"
DESCRIPTION = "Builds the element checklist and back-scheduled plan for a PPAP, then hands off to the package review."
SCHEMA = {"part_number!": "str", "revision": "str", "customer": "str", "level": "int[1,5]", "reason": "str",
          "due_date!": "date", "today": "date", "answers": {"__map__": "bool"}, "ready": ["str"],
          "owners": {"__map__": "str"}, "signoff_buffer_days": "int[0,60]"}

# Working days needed to produce each element (defaults; adjust per shop).
DURATION = {"design_records": 1, "eng_change_docs": 2, "customer_eng_approval": 10, "dfmea": 7, "pfd": 2,
            "pfmea": 5, "control_plan": 3, "msa": 5, "dimensional": 5, "material_performance": 10,
            "process_studies": 5, "lab_documentation": 2, "appearance_approval": 3, "sample_parts": 1,
            "master_sample": 1, "checking_aids": 7, "csr": 2, "psw": 1}
NEEDS_RUN = {"dimensional", "material_performance", "process_studies", "sample_parts", "master_sample"}
CONDITION = {"eng_change_docs": "change_not_on_drawing", "customer_eng_approval": "customer_requires_eng_approval",
             "dfmea": "design_responsible", "appearance_approval": "appearance_item",
             "checking_aids": "has_checking_aids", "lab_documentation": "outside_lab"}
REASON_NOTES = {
    "engineering change": "Update every element the change touches; the engineering change documents are required until the drawing is released.",
    "tooling change": "Repeat dimensional, process studies and MSA on parts from the new or moved tooling.",
    "supplier change": "Get sub-tier PPAP or material certs from the new supplier before your run.",
    "process change": "Update PFD, PFMEA and control plan first, then re-run studies on the changed process.",
}


def run(data: dict, cfg, llm):
    require(data, "part_number", "due_date")
    level = int(data.get("level", 3))
    if level not in SUBMISSION_LEVELS:
        raise InputError("level must be 1 to 5")
    due = parse_date(data["due_date"], "due_date")
    now = today(data)
    rules = load_customer(cfg, data.get("customer"))
    override = rules.get("submission_levels", {}).get(str(level))
    required = list(override) if override else list(SUBMISSION_LEVELS[level])
    answers = data.get("answers") or {}
    ready = set(data.get("ready") or [])
    owners = data.get("owners") or {}
    buffer_days = int(data.get("signoff_buffer_days", 2))
    findings: list[Finding] = []

    run_date = due - timedelta(days=buffer_days + max(DURATION[k] for k in NEEDS_RUN))
    plan = []
    for key in required:
        cond = CONDITION.get(key)
        if cond is not None:
            if answers.get(cond) is None:
                findings.append(Finding("CONFIRM_APPLIES", "info", key,
                                        f"Confirm whether {BY_KEY[key].name} applies (answer '{cond}')."))
                status_note = "confirm if applicable"
            elif not answers.get(cond):
                continue
            else:
                status_note = ""
        else:
            status_note = ""
        start_by = due - timedelta(days=buffer_days + DURATION.get(key, 2))
        if key == "psw":
            start_by = due - timedelta(days=1)
        state = "ready" if key in ready else "open"
        if state == "open":
            if now > start_by:
                state = "late"
                findings.append(Finding("ELEMENT_LATE", "error", key,
                                        f"{BY_KEY[key].name} should have started by {start_by} and is not ready."))
            elif (start_by - now).days <= 3:
                state = "at risk"
                findings.append(Finding("ELEMENT_AT_RISK", "warning", key,
                                        f"{BY_KEY[key].name} must start by {start_by} (in {(start_by - now).days} days)."))
        if key in NEEDS_RUN and state != "ready":
            status_note = (status_note + "; " if status_note else "") + f"needs production run by {run_date}"
        plan.append({"element": key, "name": BY_KEY[key].name, "owner": owners.get(key, "[assign]"),
                     "start_by": str(start_by), "status": state, "note": status_note})

    if now > run_date and any(p["element"] in NEEDS_RUN and p["status"] != "ready" for p in plan):
        findings.append(Finding("RUN_LATE", "error", "package",
                                f"The significant production run needed for studies should have happened by {run_date}."))
    for p in plan:
        if p["owner"] == "[assign]" and p["status"] != "ready":
            findings.append(Finding("NO_OWNER", "info", p["element"], f"No owner assigned for {p['name']}."))
    for ev in rules.get("required_evidence", []):
        findings.append(Finding("CSR_EVIDENCE", "info", "csr",
                                f"Customer requires: {ev['description']}. Plan where it will be recorded."))
    reason = (data.get("reason") or "initial submission").lower()
    if reason in REASON_NOTES:
        findings.append(Finding("REASON_NOTE", "info", "package", REASON_NOTES[reason]))

    done = sum(1 for p in plan if p["status"] == "ready")
    outputs = {"level": level, "due_date": str(due), "production_run_by": str(run_date), "plan": plan,
               "progress": f"{done}/{len(plan)} ready"}
    draft = "\n".join([
        f"# PPAP plan: {data['part_number']} rev {data.get('revision', '[rev]')}",
        f"Customer: {data.get('customer') or '[customer]'} | Level {level} | Reason: {reason} | PSW due {due}",
        f"Production run for studies by {run_date}. Progress: {outputs['progress']}.", "",
        md_table(["Element", "Owner", "Start by", "Status", "Note"],
                 [[p["name"], p["owner"], p["start_by"], p["status"], p["note"]] for p in plan]),
        "", "When the package is assembled, upload it on the PPAP review screen before submitting.",
    ])
    system = "You write a short PPAP kickoff note for a supplier quality team, keeping the table." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
