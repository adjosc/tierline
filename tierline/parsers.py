"""Turn uploaded files into plain text plus tables the checks can read."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

Table = list[list[str]]


@dataclass
class Document:
    name: str
    text: str = ""
    tables: dict[str, Table] = field(default_factory=dict)  # sheet name -> rows
    element: str | None = None  # PPAP element key, set by the classifier
    classified_by: str = ""     # "filename", "content", "llm" or ""
    error: str = ""


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _parse_xlsx(path: Path, doc: Document) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    try:  # read-only workbooks hold the file open until closed (blocks cleanup on Windows)
        lines = []
        for ws in wb.worksheets:
            rows: Table = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= MAX_ROWS:
                    doc.error = f"Sheet {ws.title} has more than {MAX_ROWS:,} rows; the rest were skipped."
                    break
                cells = [_cell(v) for v in row]
                if any(cells):
                    rows.append(cells)
            doc.tables[ws.title] = rows
            lines.append(f"## {ws.title}")
            lines.extend(" | ".join(r) for r in rows)
        doc.text = "\n".join(lines)
    finally:
        wb.close()


MAX_ROWS = 100_000


def _parse_csv(path: Path, doc: Document) -> None:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(raw)) if any(c.strip() for c in r)]
    doc.tables[path.stem] = rows
    doc.text = "\n".join(" | ".join(r) for r in rows)


def _parse_pdf(path: Path, doc: Document) -> None:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = [(p.extract_text() or "") for p in reader.pages]
    doc.text = "\n".join(pages)
    if not doc.text.strip():
        doc.error = "No text found in PDF (it may be a scan; OCR is not in the MVP yet)."


def parse_file(path: Path) -> Document:
    doc = Document(name=path.name)
    suffix = path.suffix.lower()
    try:
        if suffix in (".xlsx", ".xlsm"):
            _parse_xlsx(path, doc)
        elif suffix == ".csv":
            _parse_csv(path, doc)
        elif suffix == ".pdf":
            _parse_pdf(path, doc)
        elif suffix in (".txt", ".md"):
            doc.text = path.read_text(encoding="utf-8", errors="replace")
        else:
            doc.error = f"Unsupported file type {suffix}; recorded by name only."
    except Exception as exc:  # a bad file should not stop the whole review
        doc.error = f"Could not read file: {exc}"
    return doc


def find_header(rows: Table, *names: str) -> tuple[int, dict[str, int]] | None:
    """Find the first row containing all the given column names (case-insensitive,
    substring match). Returns (row index, {name: column index})."""
    wanted = [n.lower() for n in names]
    for i, row in enumerate(rows[:15]):
        low = [c.lower() for c in row]
        found = {}
        for n in wanted:
            for j, c in enumerate(low):
                if n in c and j not in found.values():
                    found[n] = j
                    break
        if len(found) == len(wanted):
            return i, found
    return None


def to_float(v: str) -> float | None:
    try:
        return float(str(v).replace("%", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
