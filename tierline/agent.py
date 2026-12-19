"""The PPAP review agent: parse -> classify -> check -> explain -> draft PSW.

The agent never submits anything. Its output is a review that a person
approves, edits or rejects.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .checks import Finding, load_customer_rules, run_all
from .classify import classify
from .config import Settings, settings as default_settings
from .elements import BY_KEY
from .guard import check_model_text
from .llm import LLM, LLMError
from .parsers import Document, parse_file


@dataclass
class Review:
    documents: list[dict]
    findings: list[dict]
    identity: dict
    psw_draft: dict
    summary: str
    summary_source: str  # "model" or "template"
    model: str
    counts: dict = field(default_factory=dict)


SYSTEM = (
    "You are a supplier quality engineer reviewing an automotive PPAP package before it is "
    "submitted to the customer. You are given findings from deterministic checks. Do not invent "
    "new findings or numbers. Write a short review for the quality manager: first a one-line "
    "verdict (ready to submit / fix before submitting), then the fixes in priority order as a "
    "numbered list, each one line, naming the document to change. Plain text, no markdown headers."
)


def _template_summary(findings: list[Finding]) -> str:
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    if not errors and not warnings:
        return "Ready to submit: no errors or warnings found by the checks. Confirm the info items."
    lines = [
        f"Fix before submitting: {len(errors)} error(s) and {len(warnings)} warning(s)."
        if errors else
        f"Review warnings before submitting: {len(warnings)} warning(s), no errors."
    ]
    for i, f in enumerate(errors + warnings, start=1):
        where = f" ({f.evidence})" if f.evidence else ""
        lines.append(f"{i}. {f.message}{where}")
    return "\n".join(lines)


def _psw_draft(docs: list[Document], identity: dict, level: int, customer: str | None) -> dict:
    present = sorted({d.element for d in docs if d.element}, key=lambda k: BY_KEY[k].number)
    return {
        "part_number": identity.get("part_number") or "[confirm]",
        "engineering_change_level": identity.get("revision") or "[confirm]",
        "customer": customer or "[confirm]",
        "submission_level": level,
        "reason_for_submission": "[select: initial submission, engineering change, tooling change, ...]",
        "elements_included": [BY_KEY[k].name for k in present],
        "declaration": "[signed by authorized supplier representative after review]",
    }


def review_package(files: list[Path], level: int = 3, customer: str | None = None,
                   part_number: str | None = None, cfg: Settings | None = None,
                   llm: LLM | None = None) -> Review:
    cfg = cfg or default_settings
    llm = llm or LLM(cfg)

    docs = [parse_file(p) for p in files]
    for d in docs:
        classify(d, llm)

    rules = load_customer_rules(cfg, customer)
    findings, identity = run_all(docs, level, part_number, rules, cfg)

    summary, source = _template_summary(findings), "template"
    if llm.enabled:
        payload = json.dumps([f.to_dict() for f in findings], indent=1)
        prompt = (f"Part {identity.get('part_number')}, revision {identity.get('revision')}, "
                  f"submission level {level}, customer {customer or 'unspecified'}.\n\nFindings:\n{payload}")
        try:
            text = llm.complete(SYSTEM, prompt).strip()
            problems = check_model_text(text, summary, prompt) if text else ["empty reply"]
            if problems:
                findings.append(Finding("MODEL_SUMMARY_REJECTED", "info", "package",
                                        "AI summary discarded, rules-based summary shown: " + "; ".join(problems)))
            else:
                summary, source = text, "model"
        except LLMError as exc:
            findings.append(Finding("MODEL_UNAVAILABLE", "info", "package",
                                    f"Model summary skipped: {exc}"))

    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("error", "warning", "info")}
    return Review(
        documents=[{"name": d.name, "element": d.element,
                    "element_name": BY_KEY[d.element].name if d.element else None,
                    "classified_by": d.classified_by, "error": d.error} for d in docs],
        findings=[f.to_dict() for f in findings],
        identity=identity,
        psw_draft=_psw_draft(docs, identity, level, customer),
        summary=summary,
        summary_source=source,
        model=llm.label,
        counts=counts,
    )
