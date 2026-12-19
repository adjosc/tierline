"""Turn a spreadsheet table (Excel sheet or CSV) into the list of records a tool expects.

Shops keep BOMs, control plans, ballooned characteristic lists, document registers and
quote logs in their own spreadsheet layouts. This finds the header row, matches each
column to a field by name or a common alias, and returns one dict per data row.
Unmatched columns are ignored; values are then checked by the tool's schema as usual.
"""

from __future__ import annotations

import re

from .base import InputError

ALIASES = {
    "component": ["component", "part", "item description", "description", "material", "item"],
    "cost": ["cost", "unit cost", "extended cost", "value", "price"],
    "origin_country": ["origin country", "country of origin", "origin", "country", "coo"],
    "originating": ["originating", "usmca originating", "qualifies", "usmca"],
    "supplier_statement_on_file": ["supplier statement", "statement on file", "supplier cert", "cert on file", "certificate"],
    "hts": ["hts", "hs code", "tariff", "hts code"],
    "id": ["id", "char", "char no", "characteristic no", "balloon", "balloon no", "no", "#", "item no"],
    "description": ["description", "characteristic", "feature", "dimension"],
    "nominal": ["nominal", "nom", "target"],
    "tol_plus": ["tol plus", "plus tol", "+tol", "tol +", "upper tol", "+"],
    "tol_minus": ["tol minus", "minus tol", "-tol", "tol -", "lower tol", "-"],
    "lsl": ["lsl", "lower limit", "min"],
    "usl": ["usl", "upper limit", "max"],
    "special": ["special", "special char", "class", "classification", "sc/cc", "symbol"],
    "op": ["op", "op no", "operation", "process number", "part/process number"],
    "char_id": ["char id", "char", "char no", "balloon", "no"],
    "characteristic": ["characteristic", "product", "product characteristic", "description"],
    "spec": ["spec", "specification", "tolerance", "product/process specification"],
    "gage": ["gage", "gauge", "evaluation/measurement technique", "measurement technique", "evaluation"],
    "frequency": ["frequency", "freq", "sample frequency", "sample size/freq"],
    "reaction_plan": ["reaction plan", "reaction"],
    "name": ["name", "document", "document name", "title", "record"],
    "date": ["date", "revision date", "rev date", "last revised", "last review"],
    "text": ["text", "notes", "content", "summary", "scope"],
    "type": ["type", "document type", "category"],
    "part_number": ["part number", "part no", "p/n", "pn", "part"],
    "material": ["material", "grade"],
    "volume_in3": ["volume in3", "volume", "envelope volume"],
    "qty": ["qty", "quantity"],
    "unit_price": ["unit price", "price", "price each"],
    "won": ["won", "awarded", "result"],
    "resolution": ["resolution", "res"],
    "characteristics": ["characteristics", "chars", "used for"],
}


def _norm(s) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_:.()\[\]]", " ", str(s or "").lower())).strip()


def _match(cell: str, fields: list[str]) -> str | None:
    c = _norm(cell)
    if not c:
        return None
    best, best_len = None, 0
    for f in fields:
        for a in ALIASES.get(f, []) + [_norm(f)]:
            if c == a and len(a) + 100 > best_len:  # exact match always wins
                best, best_len = f, len(a) + 100
            elif len(a) >= 4 and a in c and len(a) > best_len:
                best, best_len = f, len(a)
    return best


def table_to_records(rows: list[list[str]], fields: list[str]) -> list[dict]:
    for h, row in enumerate(rows[:15]):
        cols: dict[int, str] = {}
        for j, cell in enumerate(row):
            f = _match(cell, [x for x in fields if x not in cols.values()])
            if f:
                cols[j] = f
        if len(cols) >= 2:
            records = []
            for r in rows[h + 1:]:
                rec = {f: r[j] for j, f in cols.items() if j < len(r) and str(r[j]).strip() != ""}
                if rec:
                    if "characteristics" in rec and isinstance(rec["characteristics"], str):
                        rec["characteristics"] = [x.strip() for x in re.split(r"[,;/]", rec["characteristics"]) if x.strip()]
                    records.append(rec)
            return records
    raise InputError("Could not find a header row naming at least two of: " + ", ".join(fields))


def records_from_tables(tables: dict[str, list[list[str]]], item_schema: dict) -> list[dict]:
    fields = [k.rstrip("!") for k in item_schema]
    errors = []
    for name, rows in tables.items():
        try:
            return table_to_records(rows, fields)
        except InputError as exc:
            errors.append(f"{name}: {exc}")
    raise InputError("; ".join(errors) or "No table found in the file")
