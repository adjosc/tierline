"""Validate every rules file, and fingerprint the rule set so each result records
exactly which rates, limits and customer rules produced it.

Run from the command line to check a client's rules before using them:
    python -m tierline.rules_check
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .config import Settings, settings as default_settings
from .elements import BY_KEY

SEVERITIES = {"error", "warning", "info"}


def _pos(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0


def _check_shop(d: dict) -> list[str]:
    p = []
    for k in ("margin_pct", "material_scrap_pct", "standard_lead_days"):
        if k in d and not _pos(d[k]):
            p.append(f"{k} must be a number >= 0")
    if _pos(d.get("margin_pct")) and d["margin_pct"] >= 90:
        p.append("margin_pct must be below 90")
    rates = d.get("machine_rates_per_hr", {})
    if not isinstance(rates, dict) or not rates:
        p.append("machine_rates_per_hr must list at least one machine")
    else:
        p += [f"rate for {m} must be a number >= 0" for m, v in rates.items() if not _pos(v)]
    for name, m in (d.get("materials") or {}).items():
        for k in ("density_lb_in3", "price_per_lb"):
            if not _pos(m.get(k)) or m.get(k) == 0:
                p.append(f"material {name}: {k} must be a positive number")
        if not isinstance(m.get("aliases", []), list):
            p.append(f"material {name}: aliases must be a list")
    for name, f in (d.get("finishes") or {}).items():
        for k in ("per_part", "lot_charge", "lead_days"):
            if k in f and not _pos(f[k]):
                p.append(f"finish {name}: {k} must be a number >= 0")
    cap = d.get("capabilities", {})
    env = cap.get("max_envelope_in")
    if env is not None and (not isinstance(env, list) or len(env) != 3 or not all(_pos(x) for x in env)):
        p.append("capabilities.max_envelope_in must be 3 numbers")
    return p


def _check_specs(d: dict) -> list[str]:
    p = []
    for grade, g in (d.get("grades") or {}).items():
        if not g.get("aliases"):
            p.append(f"{grade}: needs at least one alias")
        for el, rng in (g.get("chemistry") or {}).items():
            if not (isinstance(rng, list) and len(rng) == 2):
                p.append(f"{grade} {el}: range must be [min, max] (null for none)")
                continue
            lo, hi = rng
            if (lo is not None and not _pos(lo)) or (hi is not None and not _pos(hi)):
                p.append(f"{grade} {el}: limits must be numbers or null")
            elif lo is not None and hi is not None and lo > hi:
                p.append(f"{grade} {el}: min {lo} is above max {hi}")
    return p


def _check_iatf(d: dict) -> list[str]:
    p, seen = [], set()
    for i, c in enumerate(d.get("clauses") or []):
        for k in ("clause", "title", "question"):
            if not isinstance(c.get(k), str) or not c.get(k):
                p.append(f"clause #{i + 1}: missing {k}")
        if not c.get("terms") or not all(isinstance(t, str) and t == t.lower() for t in c.get("terms", [])):
            p.append(f"clause {c.get('clause')}: terms must be a non-empty list of lowercase text")
        if c.get("clause") in seen:
            p.append(f"clause {c.get('clause')} listed twice")
        seen.add(c.get("clause"))
    return p


def _check_customer(d: dict) -> list[str]:
    p = []
    for lvl, keys in (d.get("submission_levels") or {}).items():
        if lvl not in {"1", "2", "3", "4", "5"}:
            p.append(f"submission_levels: unknown level {lvl}")
        for k in keys if isinstance(keys, list) else []:
            if k not in BY_KEY:
                p.append(f"submission_levels {lvl}: unknown element '{k}'")
    for i, ev in enumerate(d.get("required_evidence") or []):
        if not ev.get("id") or not ev.get("description"):
            p.append(f"required_evidence #{i + 1}: needs id and description")
        if not ev.get("any_of") or not all(isinstance(t, str) for t in ev.get("any_of", [])):
            p.append(f"required_evidence {ev.get('id')}: any_of must be a list of text")
        if ev.get("severity", "warning") not in SEVERITIES:
            p.append(f"required_evidence {ev.get('id')}: severity must be error, warning or info")
    for step, days in (d.get("eight_d_deadlines_days") or {}).items():
        if not (isinstance(days, int) and 0 < days <= 365):
            p.append(f"eight_d_deadlines_days {step}: must be whole days 1-365")
    return p


CHECKS = {"shop.json": _check_shop, "materials/specs.json": _check_specs, "iatf_clauses.json": _check_iatf}


def rule_files(cfg: Settings) -> list[Path]:
    return sorted(p for p in cfg.rules_dir.rglob("*.json") if p.is_file())


def validate(cfg: Settings | None = None) -> dict[str, list[str]]:
    cfg = cfg or default_settings
    problems: dict[str, list[str]] = {}
    for path in rule_files(cfg):
        rel = path.relative_to(cfg.rules_dir).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            problems[rel] = [f"not valid JSON: {exc}"]
            continue
        if not isinstance(data, dict):
            problems[rel] = ["top level must be a JSON object"]
            continue
        check = CHECKS.get(rel) or (_check_customer if rel.startswith("customers/") else None)
        found = check(data) if check else []
        if found:
            problems[rel] = found
    for required in CHECKS:
        if not (cfg.rules_dir / required).exists():
            problems.setdefault(required, []).append("file is missing")
    return problems


def fingerprint(cfg: Settings | None = None) -> str:
    cfg = cfg or default_settings
    h = hashlib.sha256()
    for path in rule_files(cfg):
        h.update(path.relative_to(cfg.rules_dir).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()[:12]


if __name__ == "__main__":
    found = validate()
    for f, ps in found.items():
        for x in ps:
            print(f"{f}: {x}")
    print(f"Rules version {fingerprint()}: " + ("OK" if not found else f"{sum(map(len, found.values()))} problem(s)"))
    raise SystemExit(1 if found else 0)
