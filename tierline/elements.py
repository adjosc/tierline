"""The 18 PPAP elements (AIAG PPAP 4th edition) and how to recognise each one."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Element:
    number: int
    key: str
    name: str
    keywords: tuple[str, ...]
    physical: bool = False  # a physical item (sample, master sample), not a document


ELEMENTS: tuple[Element, ...] = (
    Element(1, "design_records", "Design records", ("design record", "drawing", "print", "dwg", "ballooned")),
    Element(2, "eng_change_docs", "Authorized engineering change documents", ("engineering change", "ecn", "ecr", "change notice", "change request")),
    Element(3, "customer_eng_approval", "Customer engineering approval", ("engineering approval", "customer approval", "eng approval")),
    Element(4, "dfmea", "Design FMEA", ("dfmea", "design fmea", "design failure mode")),
    Element(5, "pfd", "Process flow diagram", ("process flow", "pfd", "flow diagram", "flowchart")),
    Element(6, "pfmea", "Process FMEA", ("pfmea", "process fmea", "process failure mode")),
    Element(7, "control_plan", "Control plan", ("control plan", "controlplan")),
    Element(8, "msa", "Measurement system analysis", ("msa", "gage r&r", "gauge r&r", "grr", "measurement system")),
    Element(9, "dimensional", "Dimensional results", ("dimensional", "layout", "dim results", "inspection results")),
    Element(10, "material_performance", "Material / performance test results", ("material", "performance test", "test results", "material cert", "lab report")),
    Element(11, "process_studies", "Initial process studies", ("capability", "cpk", "ppk", "process study", "spc")),
    Element(12, "lab_documentation", "Qualified laboratory documentation", ("laboratory", "lab scope", "iso 17025", "accreditation")),
    Element(13, "appearance_approval", "Appearance approval report", ("appearance approval", "aar")),
    Element(14, "sample_parts", "Sample production parts", ("sample production part", "sample parts"), physical=True),
    Element(15, "master_sample", "Master sample", ("master sample",), physical=True),
    Element(16, "checking_aids", "Checking aids", ("checking aid", "check fixture", "gage list", "gauge list")),
    Element(17, "csr", "Customer-specific requirements records", ("customer specific", "customer-specific", "csr")),
    Element(18, "psw", "Part submission warrant", ("part submission warrant", "psw", "warrant")),
)

BY_KEY = {e.key: e for e in ELEMENTS}

# Elements that only apply in some cases. They are reported as "confirm if
# applicable" instead of as missing.
CONDITIONAL = {
    "eng_change_docs",       # only when a change is not yet on the drawing
    "customer_eng_approval",  # only when the customer requires it
    "dfmea",                  # only when the supplier is design responsible
    "appearance_approval",    # only for appearance items
    "checking_aids",          # only when part-specific checking aids exist
    "lab_documentation",      # only when an outside lab ran tests
}

# Which elements must be SUBMITTED at each level. AIAG Table 4.2 has more
# nuance (some elements are "retain" rather than "submit" at levels 2 and 4,
# and level 4 is defined by the customer). Levels 2 and 4 here are a
# simplified default: override them per customer in rules/customers/*.json.
_ALL_DOCS = tuple(e.key for e in ELEMENTS if not e.physical)
SUBMISSION_LEVELS: dict[int, tuple[str, ...]] = {
    1: ("psw",),
    2: ("psw", "design_records", "dimensional", "material_performance"),
    3: _ALL_DOCS,
    4: ("psw",),
    5: _ALL_DOCS,
}
