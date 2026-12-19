"""Declarative input checking for module inputs.

A schema is a dict of field -> spec. A field name ending in "!" is required.
Specs:
  "str" | "num" | "int" | "date" | "bool" | "any"
  "num[lo,hi]" / "int[lo,hi]"      inclusive range (either bound may be empty)
  [spec]                           list of items (a single non-list value becomes a one-item list)
  {"__map__": spec}                object with any keys, every value checked against spec
  {"field": spec, ...}             object with known fields (unknown fields are kept as-is)

Values are converted where it is safe (5 -> "5" for text, "12.5" -> 12.5 for numbers,
"yes" -> True). None and "" mean "not given" and are removed, so module defaults apply.
Anything else raises InputError naming the exact field, e.g. "bom[2].cost must be a number".
"""

from __future__ import annotations

import math
import re
from datetime import date

from .base import InputError, parse_date

_SPEC = re.compile(r"^(str|num|int|date|bool|any)(?:\[([^,\]]*),([^\]]*)\])?$")
_TRUE = {"true", "yes", "y", "1", "x"}
_FALSE = {"false", "no", "n", "0"}
MAX_TEXT = 2_000_000  # characters; bigger inputs are almost certainly a mistake
MAX_ITEMS = 20_000


def _scalar(value, spec: str, path: str):
    m = _SPEC.match(spec)
    if not m:
        raise ValueError(f"Bad schema spec {spec!r} at {path}")
    kind, lo, hi = m.group(1), m.group(2), m.group(3)
    if kind == "any":
        return value
    if kind == "str":
        if isinstance(value, str):
            if len(value) > MAX_TEXT:
                raise InputError(f"{path} is too long ({len(value):,} characters)")
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
        raise InputError(f"{path} must be text")
    if kind == "bool":
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in _TRUE:
            return True
        if s in _FALSE:
            return False
        raise InputError(f"{path} must be true or false")
    if kind == "date":
        if isinstance(value, date):
            return value
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise InputError(f"{path} must be a date (YYYY-MM-DD)")
        try:
            return parse_date(value, path)
        except InputError:
            raise InputError(f"{path} must be a date (YYYY-MM-DD), got {str(value)[:30]!r}")
    # num / int
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InputError(f"{path} must be a number")
    try:
        x = float(str(value).replace(",", "").replace("$", "").replace("%", "").strip()) if isinstance(value, str) else float(value)
    except ValueError:
        raise InputError(f"{path} must be a number, got {str(value)[:30]!r}")
    if not math.isfinite(x):
        raise InputError(f"{path} must be a finite number")
    if kind == "int":
        if not x.is_integer():
            raise InputError(f"{path} must be a whole number")
        x = int(x)
    if lo not in (None, "") and x < float(lo):
        raise InputError(f"{path} must be at least {lo}")
    if hi not in (None, "") and x > float(hi):
        raise InputError(f"{path} must be at most {hi}")
    return x


def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def coerce(value, spec, path: str = "input"):
    if isinstance(spec, list):
        if isinstance(value, (str, int, float, dict)) and not isinstance(value, bool):
            value = [value]
        if not isinstance(value, list):
            raise InputError(f"{path} must be a list")
        if len(value) > MAX_ITEMS:
            raise InputError(f"{path} has too many items ({len(value):,})")
        out = []
        for i, item in enumerate(value):
            if _empty(item):
                continue
            out.append(coerce(item, spec[0], f"{path}[{i}]"))
        return out
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            raise InputError(f"{path} must be an object")
        if "__map__" in spec:
            return {str(k): coerce(v, spec["__map__"], f"{path}.{k}") for k, v in value.items() if not _empty(v)}
        out = {k: v for k, v in value.items() if k not in {f.rstrip("!") for f in spec}}
        for field, sub in spec.items():
            name, required = field.rstrip("!"), field.endswith("!")
            v = value.get(name)
            if _empty(v) or (isinstance(v, (list, dict)) and not v):
                if required:
                    raise InputError(f"Missing required input: {path + '.' if path != 'input' else ''}{name}")
                continue
            cv = coerce(v, sub, f"{path}.{name}" if path != "input" else name)
            if required and isinstance(cv, (list, dict)) and not cv:
                raise InputError(f"Missing required input: {name}")
            out[name] = cv
        return out
    return _scalar(value, spec, path)


def coerce_lenient(value: dict, spec: dict) -> tuple[dict, list[str]]:
    """Like coerce for one object, but drops fields that fail instead of raising.
    Used for values extracted from free text or returned by a model."""
    out, dropped = {}, []
    for field, sub in spec.items():
        name = field.rstrip("!")
        if name not in value or _empty(value[name]):
            continue
        try:
            out[name] = coerce(value[name], sub, name)
        except InputError as exc:
            dropped.append(str(exc))
    return out, dropped
