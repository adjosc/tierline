"""Tierline modules, ranked by client value. PPAP package review lives in tierline.agent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from .. import __version__, rules_check
from ..config import Settings, settings as default_settings
from ..llm import LLM
from . import (cert_check, csr_tracker, eco_impact, edi_release, eight_d, iatf_audit, ppap_prep, quoting,
               usmca_origin, work_instructions)
from .base import InputError, Result, load_sample
from .schema import coerce


@dataclass(frozen=True)
class ModuleInfo:
    key: str
    rank: int
    title: str
    description: str
    run: Callable
    schema: dict


MODULES = sorted(
    (ModuleInfo(m.KEY, m.RANK, m.TITLE, m.DESCRIPTION, m.run, m.SCHEMA) for m in
     (quoting, ppap_prep, eight_d, edi_release, csr_tracker, eco_impact, cert_check, iatf_audit,
      usmca_origin, work_instructions)),
    key=lambda m: m.rank,
)
BY_KEY = {m.key: m for m in MODULES}


def run_module(key: str, data: dict, cfg: Settings | None = None, llm: LLM | None = None) -> Result:
    if key not in BY_KEY:
        raise InputError(f"Unknown module '{key}'")
    if not isinstance(data, dict):
        raise InputError("Input must be a JSON object")
    cfg = cfg or default_settings
    clean = coerce(data, BY_KEY[key].schema)  # raises InputError naming the bad field
    problems = rules_check.validate(cfg)
    needed = [f for f in problems if f in RULE_FILES.get(key, ())]
    customer = clean.get("customer")
    if customer:
        cust_file = "customers/" + re.sub(r"[^a-z0-9_]+", "_", str(customer).lower()).strip("_") + ".json"
        if cust_file in problems:
            needed.append(cust_file)
    if needed:
        raise InputError("Fix the rules before running this tool: " + "; ".join(
            f"{f}: {', '.join(problems[f][:3])}" for f in needed) + ". Check with: python -m tierline.rules_check")
    result = BY_KEY[key].run(clean, cfg, llm or LLM(cfg))
    result.app_version = __version__
    result.rules_version = rules_check.fingerprint(cfg)
    return result


RULE_FILES = {"quoting": ("shop.json",), "cert_check": ("materials/specs.json",), "iatf_audit": ("iatf_clauses.json",)}


__all__ = ["MODULES", "BY_KEY", "run_module", "InputError", "Result", "load_sample"]
