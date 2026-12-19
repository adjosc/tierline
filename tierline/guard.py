"""Checks on model-written text before anyone sees it.

The model may only reword. A draft is rejected (and the rules-based template is used
instead) when it:
  - contains a number that appears nowhere in the template, the prompt or the data,
  - drops the "[to complete]" / "[to confirm]" markers that show missing information,
  - is far shorter than the template (content was dropped),
  - claims something was sent, submitted or approved.
"""

from __future__ import annotations

import re

_NUM = re.compile(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?")
_MARKER = re.compile(r"\[(?:to complete|to confirm|confirm|assign)[^\]]*\]", re.I)
_CLAIMS = re.compile(r"\b(has been|have been|was|were)\s+(sent|submitted|approved|shipped)\b", re.I)
SMALL_INT_OK = 12  # list numbering, D1-D8 steps, etc.


def _norm(token: str) -> str | None:
    s = token.replace(",", "")
    try:
        float(s)
    except ValueError:
        return None
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.lstrip("0") or "0"


def numbers(text: str) -> set[str]:
    return {n for n in (_norm(t) for t in _NUM.findall(text or "")) if n is not None}


def check_model_text(text: str, template: str, *sources: str) -> list[str]:
    problems = []
    allowed = numbers(template)
    for s in sources:
        allowed |= numbers(s)
    invented = sorted(n for n in numbers(text) - allowed
                      if not (n.isdigit() and int(n) <= SMALL_INT_OK))
    if invented:
        problems.append("numbers not in the source data: " + ", ".join(invented[:8]))
    # Markers may be translated, so count any [bracketed] placeholder in the model text.
    if len(re.findall(r"\[[^\]\n]{2,60}\]", text)) < len(_MARKER.findall(template)):
        problems.append("removed some [to complete] / [to confirm] markers")
    if len(text.strip()) < 0.3 * len(template.strip()):
        problems.append("much shorter than the source; content may be missing")
    if _CLAIMS.search(text) and not _CLAIMS.search(template):
        problems.append("claims something was sent, submitted, approved or shipped")
    return problems
