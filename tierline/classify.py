"""Decide which PPAP element each uploaded document is."""

from __future__ import annotations

import re

from .elements import BY_KEY, ELEMENTS
from .llm import LLM, LLMError
from .parsers import Document


def _score(text: str) -> dict[str, int]:
    low = text.lower()
    scores: dict[str, int] = {}
    for e in ELEMENTS:
        n = 0
        for kw in e.keywords:
            # word-ish boundary so "msa" does not match "message"
            n += len(re.findall(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])", low))
        if n:
            scores[e.key] = n
    return scores


def classify(doc: Document, llm: LLM | None = None) -> None:
    # 1. File name is the strongest signal ("PFMEA_rev_C.xlsx").
    name = re.sub(r"[_\-.]+", " ", doc.name.rsplit(".", 1)[0])
    by_name = _score(name)
    if by_name:
        doc.element = max(by_name, key=by_name.get)
        doc.classified_by = "filename"
        return

    # 2. Keywords in the first part of the content.
    by_text = _score(doc.text[:4000])
    if by_text:
        best = max(by_text, key=by_text.get)
        if by_text[best] >= 2:
            doc.element = best
            doc.classified_by = "content"
            return

    # 3. Ask the model, if one is configured.
    if llm and llm.enabled and doc.text.strip():
        options = "\n".join(f"{e.key}: {e.name}" for e in ELEMENTS)
        try:
            answer = llm.complete(
                "You classify automotive PPAP documents. Reply with exactly one key from the list, or 'unknown'.",
                f"Keys:\n{options}\n\nFile name: {doc.name}\nContent (start):\n{doc.text[:3000]}",
                max_tokens=20,
            ).strip().lower()
            key = answer.split()[0].strip(".,") if answer else ""
            if key in BY_KEY:
                doc.element = key
                doc.classified_by = "llm"
        except LLMError as exc:
            doc.error = doc.error or f"Model classification failed: {exc}"
