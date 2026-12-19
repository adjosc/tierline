"""Mutate every sample input in many bad ways. Any exception other than InputError is a bug.
Used by tests/test_robustness.py; run directly to print a crash report."""

from __future__ import annotations

import copy
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tierline.config import settings  # noqa: E402
from tierline.llm import LLM  # noqa: E402
from tierline.modules import MODULES, InputError, load_sample, run_module  # noqa: E402

BAD = [None, "", "abc", -5, 0, 3.7, [], {}, ["x"], [{}], [None], {"a": 1}, True, "2026-13-45", "1e999"]


def mutations(data):
    yield "empty", {}
    for key in list(data):
        d = copy.deepcopy(data)
        del d[key]
        yield f"drop {key}", d
        for b in BAD:
            d = copy.deepcopy(data)
            d[key] = b
            yield f"{key}={b!r}", d
        v = data[key]
        if isinstance(v, list) and v and isinstance(v[0], dict):
            for sub in list(v[0]):
                for b in BAD:
                    d = copy.deepcopy(data)
                    d[key][0][sub] = b
                    yield f"{key}[0].{sub}={b!r}", d
        if isinstance(v, dict):
            for sub in list(v):
                for b in BAD:
                    d = copy.deepcopy(data)
                    d[key][sub] = b
                    yield f"{key}.{sub}={b!r}", d


def crashes():
    cfg = replace(settings, llm_provider="none")
    llm = LLM(cfg)
    out = []
    for m in MODULES:
        for label, data in mutations(load_sample(m.key)):
            try:
                run_module(m.key, data, cfg, llm)
            except InputError:
                pass
            except Exception as exc:  # noqa: BLE001
                out.append((m.key, label, f"{type(exc).__name__}: {exc}"))
    return out


if __name__ == "__main__":
    found = crashes()
    seen = set()
    for key, label, err in found:
        sig = (key, err.split(":")[0], label.split("=")[0])
        if sig in seen:
            continue
        seen.add(sig)
        print(f"{key:18} {label[:50]:50} {err[:110]}")
    print(f"\n{len(found)} crashing inputs")
