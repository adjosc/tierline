"""Shared pieces for every Tierline module.

Each module takes a plain dict of inputs, runs deterministic checks, and returns a
Result: findings (error / warning / info), structured outputs, and a draft document
for a person to review. The optional AI model only rewrites the draft; it never
decides pass or fail and never sends anything.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

from ..checks import Finding
from ..config import Settings
from ..guard import check_model_text
from ..llm import LLM, LLMError

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "modules"


class InputError(ValueError):
    """Bad or missing input. The API turns this into a 400 response."""


@dataclass
class Result:
    module: str
    title: str
    findings: list[dict]
    outputs: dict
    draft: str
    draft_source: str  # "template" or "model"
    model: str
    counts: dict = field(default_factory=dict)
    app_version: str = ""
    rules_version: str = ""  # fingerprint of every rules file used, for traceability

    def to_dict(self) -> dict:
        return asdict(self)


def require(data: dict, *keys: str) -> None:
    missing = [k for k in keys if data.get(k) in (None, "", [], {})]
    if missing:
        raise InputError(f"Missing required input: {', '.join(missing)}")


def parse_date(value, name: str = "date") -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise InputError(f"Could not read {name} '{value}'. Use YYYY-MM-DD.")


def today(data: dict) -> date:
    """Inputs may pin 'today' so results are repeatable in tests."""
    return parse_date(data.get("today"), "today") or date.today()


def num(value, default: float | None = None) -> float | None:
    if value in (None, ""):
        return default
    try:
        return float(str(value).replace(",", "").replace("$", "").replace("%", "").strip())
    except ValueError:
        return default


def load_rules(cfg: Settings, *parts: str, default=None):
    path = cfg.rules_dir.joinpath(*parts)
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text(encoding="utf-8"))


def load_customer(cfg: Settings, customer: str | None) -> dict:
    if not customer:
        return {}
    key = re.sub(r"[^a-z0-9_]+", "_", customer.lower()).strip("_")
    return load_rules(cfg, "customers", f"{key}.json")


def load_sample(key: str) -> dict:
    path = SAMPLES / f"{key}.json"
    if not path.exists():
        raise InputError(f"No sample for module '{key}'")
    return json.loads(path.read_text(encoding="utf-8"))


def words(text: str) -> set[str]:
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "at", "is", "was",
            "are", "be", "by", "from", "not", "no", "part", "parts"}
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in stop}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def parse_json_block(text: str) -> dict | None:
    """Pull the first JSON object out of a model reply."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def finish(module: str, title: str, findings: list[Finding], outputs: dict, template_draft: str,
           llm: LLM, system: str | None = None, prompt: str | None = None,
           max_tokens: int = 2000, source_data: dict | None = None) -> Result:
    draft, source = template_draft, "template"
    if system and llm.enabled:
        try:
            text = llm.complete(system, prompt or template_draft, max_tokens).strip()
            problems = check_model_text(text, template_draft, prompt or "", json.dumps(jsonable(outputs)),
                                        json.dumps(source_data or {}, default=str)) if text else ["empty reply"]
            if problems:
                findings.append(Finding("MODEL_DRAFT_REJECTED", "warning", "model",
                                        "The AI draft was discarded and the rules-based draft is shown instead: "
                                        + "; ".join(problems) + "."))
            else:
                draft, source = text, "model"
        except LLMError as exc:
            findings.append(Finding("MODEL_UNAVAILABLE", "info", "model", f"Model draft skipped: {exc}"))
    order = {"error": 0, "warning": 1, "info": 2}
    findings = sorted(findings, key=lambda f: order.get(f.severity, 3))
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("error", "warning", "info")}
    return Result(module, title, [f.to_dict() for f in findings], jsonable(outputs), draft, source, llm.label, counts)


def jsonable(v):
    """Dates to ISO strings, tuples/sets to lists, so every result can be stored and returned as JSON."""
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v != v:  # NaN
        return None
    return v


def md_table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
    return "\n".join(out)


NO_INVENT = (" Use only the facts and numbers given. Do not invent values, dates, names or test "
             "results. Keep every number exactly as given. Mark anything that still needs a person "
             "with [to confirm].")
