"""8. IATF 16949 audit gap check and mock audit.

Maps the shop's QMS documents and records (names, dates and any text) to the
clauses auditors commonly sample, reports coverage and gaps, flags records that
are too old (management review, internal audit, contingency test), and produces a
mock-audit question list with the evidence to pull for each question.
"""

from __future__ import annotations

from ..checks import Finding
from .base import NO_INVENT, finish, load_rules, md_table, parse_date, require, today

KEY, RANK, TITLE = "iatf_audit", 8, "IATF 16949 audit gap check"
DESCRIPTION = "Maps QMS documents to IATF clauses, finds gaps and stale records, and builds a mock audit."
SCHEMA = {"today": "date", "documents!": [{"name": "str", "text": "str", "date": "date"}]}


def run(data: dict, cfg, llm):
    require(data, "documents")
    rules = load_rules(cfg, "iatf_clauses.json")
    clauses = rules.get("clauses", [])
    docs = data["documents"]
    now = today(data)
    findings: list[Finding] = []
    matrix = []
    for c in clauses:
        hits = [d for d in docs if any(t in (d.get("name", "") + " " + d.get("text", "")).lower() for t in c["terms"])]
        matrix.append({"clause": c["clause"], "title": c["title"], "core": c["core"],
                       "evidence": [d.get("name") or "(unnamed document)" for d in hits], "question": c["question"]})
        if not hits:
            findings.append(Finding("CLAUSE_GAP", "error" if c["core"] else "warning", c["clause"],
                                    f"No evidence found for {c['clause']} {c['title']}.", c["question"]))

    for term, months in rules.get("max_age_months", {}).items():
        matches = [d for d in docs if term in d.get("name", "").lower() and d.get("date")]
        if not matches:
            continue
        latest = max(parse_date(d["date"], d.get("name", "date")) for d in matches)
        age = (now.year - latest.year) * 12 + (now.month - latest.month)
        if age > months:
            findings.append(Finding("RECORD_STALE", "error", term,
                                    f"Latest {term} record is from {latest} ({age} months ago; expected within {months})."))
    for d in docs:
        if d.get("date"):
            dt = parse_date(d["date"], d.get("name", "date"))
            if (now - dt).days > 3 * 365:
                findings.append(Finding("DOC_NOT_REVIEWED", "info", d.get("name", "doc"),
                                        f"{d.get('name')} last revised {dt}. Confirm it is still current."))

    covered = sum(1 for m in matrix if m["evidence"])
    core = [m for m in matrix if m["core"]]
    core_cov = sum(1 for m in core if m["evidence"])
    outputs = {"coverage": f"{covered}/{len(matrix)}", "core_coverage": f"{core_cov}/{len(core)}",
               "coverage_pct": round(100 * covered / len(matrix)) if matrix else 0, "matrix": matrix}
    gaps = [m for m in matrix if not m["evidence"]]
    draft = "\n".join([
        "# IATF 16949 audit readiness",
        f"Coverage: {outputs['coverage']} clauses ({outputs['coverage_pct']}%), core clauses {outputs['core_coverage']}.", "",
        "## Gaps to close first",
        md_table(["Clause", "Topic", "Core"], [[g["clause"], g["title"], "yes" if g["core"] else ""] for g in gaps]) if gaps else "None found.",
        "", "## Mock audit",
        *[f"{i}. ({m['clause']}) {m['question']}  \n   Evidence: {', '.join(m['evidence']) or '**none - gap**'}" for i, m in enumerate(matrix, 1)],
        "", "Matching is by document name and text keywords. An auditor samples records on the floor, so walk each question with real records.",
    ])
    system = "You are an experienced IATF 16949 lead auditor preparing a small supplier for its audit." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
