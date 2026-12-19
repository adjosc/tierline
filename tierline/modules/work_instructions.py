"""10. Work instruction generator.

Turns an engineer's rough notes for one operation into a numbered standard work
instruction: one action per step, key points pulled out, PPE and hazards up front,
and every control-plan check for that operation built in with gage, frequency and
reaction plan. Flags missing PPE, steps with no clear action and control-plan rows
with no reaction plan. Translations need the AI model and a bilingual review.
"""

from __future__ import annotations

import re

from ..checks import Finding
from .base import NO_INVENT, finish, md_table, require

KEY, RANK, TITLE = "work_instructions", 10, "Work instruction generator"
DESCRIPTION = "Builds standard work instructions from notes and the control plan, with checks, PPE and key points."

SCHEMA = {"part_number": "str", "revision": "str", "operation!": "str", "notes!": ["str"],
          "control_plan": [{"op": "str", "char_id": "str", "characteristic": "str", "spec": "str", "gage": "str",
                            "frequency": "str", "reaction_plan": "str"}],
          "ppe": ["str"], "hazards": ["str"], "languages": ["str"]}

VERBS = {"load", "unload", "clamp", "unclamp", "place", "remove", "insert", "press", "start", "stop", "check", "measure",
         "inspect", "verify", "record", "deburr", "wipe", "clean", "blow", "tighten", "torque", "set", "select", "scan",
         "pack", "label", "move", "open", "close", "push", "pull", "align", "apply", "turn", "lift", "lower", "mark",
         "drill", "tap", "cut", "weld", "assemble", "attach", "install", "replace", "wait", "confirm", "put", "pick",
         "hold", "rotate", "position", "fill", "empty", "dispose", "segregate", "tag", "run", "cycle", "zero", "secure"}
KEY_POINT = re.compile(r"\b(make sure|ensure|be careful|don't|do not|never|always|caution|watch for)\b", re.I)
MACHINE = re.compile(r"\b(cnc|press|mill|lathe|saw|weld|grind|drill|robot|forklift|hoist|laser)\b", re.I)


def _split(notes) -> list[str]:
    if isinstance(notes, str):
        notes = [notes]
    notes = [line for n in notes for line in re.split(r"\n+|;\s*", str(n))]
    steps = []
    for n in notes:
        for part in re.split(r",?\s+then\s+|\.\s+(?=[A-Z])", str(n).strip()):
            part = part.strip(" .-*")
            if part:
                steps.append(part[0].upper() + part[1:])
    return steps


def run(data: dict, cfg, llm):
    require(data, "operation", "notes")
    op = str(data["operation"])
    op_code = (re.search(r"\bOP\s*-?\s*(\d+)", op, re.I) or [None, None])[1]
    findings: list[Finding] = []
    steps = []
    for i, s in enumerate(_split(data["notes"]), 1):
        first = re.findall(r"[a-z]+", s.lower())[:1]
        if not first or first[0] not in VERBS:
            findings.append(Finding("STEP_NO_ACTION", "warning", f"step {i}",
                                    f"Step {i} does not start with a clear action verb: '{s[:80]}'."))
        kp = KEY_POINT.search(s)
        steps.append({"n": i, "action": s, "key_point": s[kp.start():] if kp else "", "source": "notes"})

    cp_rows = [r for r in (data.get("control_plan") or [])
               if not op_code or str(r.get("op", "")).lstrip("OPop -") in (op_code, f"{op_code}")]
    for r in cp_rows:
        text = f"Check {r.get('characteristic')} ({r.get('spec', '')}) with {r.get('gage', '[gage]')} {r.get('frequency', '[frequency]')}"
        covered = any((r.get("characteristic") or "").lower() in s["action"].lower() for s in steps)
        if not r.get("reaction_plan"):
            findings.append(Finding("NO_REACTION_PLAN", "error", r.get("char_id", "cp"),
                                    f"Control plan row for {r.get('characteristic')} has no reaction plan."))
        if not covered:
            steps.append({"n": len(steps) + 1, "action": text + ".",
                          "key_point": f"If out of spec: {r.get('reaction_plan') or '[reaction plan missing]'}", "source": "control plan"})
            findings.append(Finding("CHECK_ADDED", "info", r.get("char_id", "cp"),
                                    f"Added control-plan check for {r.get('characteristic')} that the notes did not mention."))
    ppe = data.get("ppe") or []
    hazards = data.get("hazards") or []
    if not ppe and (hazards or MACHINE.search(op + " " + " ".join(s["action"] for s in steps))):
        findings.append(Finding("NO_PPE", "error", "safety", "Machine operation with no PPE listed. Add the required PPE."))
    if data.get("languages") and not llm.enabled:
        findings.append(Finding("TRANSLATION_NEEDS_MODEL", "info", "language",
                                f"Translation to {', '.join(data['languages'])} needs the AI model; have a bilingual lead verify it."))

    outputs = {"operation": op, "steps": steps, "control_plan_rows": cp_rows, "ppe": ppe, "hazards": hazards}
    draft = "\n".join([
        f"# Work instruction: {data.get('part_number', '[part]')} {op}",
        f"Rev {data.get('revision', 'A')} | Prepared by [name] | Approved by [quality]", "",
        "## Safety", f"- PPE: {', '.join(ppe) if ppe else '[to complete]'}", *[f"- Hazard: {h}" for h in hazards], "",
        "## Steps", md_table(["#", "Action", "Key point / reason"], [[s["n"], s["action"], s["key_point"]] for s in steps]), "",
        "## If something is wrong", "Stop, tag the parts, and call the team leader. Do not adjust the process without approval.",
    ])
    if data.get("languages") and llm.enabled:
        system = ("Translate this shop-floor work instruction into the languages listed, one full copy per language, "
                  "after the English. Keep numbers, specs, part numbers and table structure exactly." + NO_INVENT)
        prompt = f"Languages: {', '.join(data['languages'])}\n\n{draft}"
    else:
        system = ("Rewrite each step of this shop-floor work instruction in short, plain words for operators. "
                  "Keep the table structure and every spec, gage and frequency exactly." + NO_INVENT)
        prompt = draft
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, prompt, max_tokens=3000)
