"""9. USMCA origin worksheet (regional value content).

Calculates regional value content from the bill of materials by the net cost or
transaction value method, shows how much headroom the part has, lists which
components drive the non-originating value and which supplier origin statements
are missing, and drafts the certification-of-origin data elements.

This is a worksheet, not a determination. Thresholds, tariff-shift rules and the
origin criterion must be confirmed by a licensed customs broker or trade counsel,
and the certification is signed by an authorized person at the company.
"""

from __future__ import annotations

from ..checks import Finding
from .base import NO_INVENT, InputError, finish, md_table, num, require

KEY, RANK, TITLE = "usmca_origin", 9, "USMCA origin worksheet"
DESCRIPTION = "Calculates RVC from the BOM, flags missing supplier origin proof, and drafts the certification data."

SCHEMA = {"part_number!": "str", "description": "str", "hts": "str", "method": "str",
          "net_cost": "num[0,1000000000]", "transaction_value": "num[0,1000000000]", "threshold_pct!": "num[0,100]",
          "bom!": [{"component": "str", "cost": "num[0,1000000000]", "origin_country": "str", "originating": "bool",
                    "supplier_statement_on_file": "bool", "hts": "str"}],
          "parties": {"__map__": "str"}, "blanket_period": "str", "bom_total_check": "num"}

REGION = {"US", "USA", "UNITED STATES", "MX", "MEXICO", "CA", "CANADA"}


def run(data: dict, cfg, llm):
    require(data, "part_number", "bom", "threshold_pct")
    method = (data.get("method") or "net_cost").lower()
    if method not in ("net_cost", "transaction_value"):
        raise InputError("method must be net_cost or transaction_value")
    base = num(data.get("net_cost") if method == "net_cost" else data.get("transaction_value"))
    if not base or base <= 0:
        raise InputError(f"{'net_cost' if method == 'net_cost' else 'transaction_value'} must be a positive number")
    threshold = num(data["threshold_pct"])
    findings: list[Finding] = []
    rows, vnm, unknown = [], 0.0, 0.0

    for c in data["bom"]:
        cost = num(c.get("cost"), 0)
        country = (c.get("origin_country") or "").strip().upper()
        orig = c.get("originating")
        if orig is None:
            if not country:
                status = "unknown"
            elif country not in REGION:
                status = "non-originating"
            else:
                status = "unknown"  # made in the region is not the same as originating under USMCA
        else:
            status = "originating" if orig else "non-originating"
        if status == "originating" and not c.get("supplier_statement_on_file"):
            findings.append(Finding("NO_SUPPLIER_STATEMENT", "warning", c.get("component", "?"),
                                    f"{c.get('component')} is claimed originating but no supplier origin statement is on file.",
                                    "Get a supplier certification or keep the cost / origin records that support it."))
        if status != "originating":
            vnm += cost  # unknown origin is treated as non-originating (conservative)
        if status == "unknown":
            unknown += cost
            findings.append(Finding("ORIGIN_UNKNOWN", "warning", c.get("component", "?"),
                                    f"Origin of {c.get('component')} (${cost:,.2f}) is not established; counted as non-originating."))
        rows.append({"component": c.get("component"), "cost": cost, "country": country or "?", "status": status})

    rvc = (base - vnm) / base * 100
    qualifies = rvc >= threshold
    headroom = base * (1 - threshold / 100) - vnm  # more non-originating $ the part could absorb
    best_case = (base - (vnm - unknown)) / base * 100
    if qualifies:
        sev = "warning" if rvc - threshold < 5 else "info"
        findings.append(Finding("RVC_PASS", sev, "rvc", f"RVC {rvc:.1f}% meets the {threshold:.0f}% threshold (headroom ${headroom:,.2f})."))
    else:
        msg = f"RVC {rvc:.1f}% is below the {threshold:.0f}% threshold; short by ${-headroom:,.2f} of non-originating value."
        if unknown and best_case >= threshold:
            msg += f" It would pass ({best_case:.1f}%) if the unknown-origin components are proven originating."
        findings.append(Finding("RVC_FAIL", "error", "rvc", msg))
    if num(data.get("bom_total_check")) and abs(sum(r["cost"] for r in rows) - num(data["bom_total_check"])) > 0.01:
        findings.append(Finding("BOM_TOTAL_MISMATCH", "warning", "bom", "BOM component costs do not add up to the expected material total."))
    findings.append(Finding("COUNSEL_REVIEW", "info", "rvc",
                            "Confirm threshold, tariff-shift rule, method and origin criterion with a customs broker or trade counsel."))

    drivers = sorted([r for r in rows if r["status"] != "originating"], key=lambda r: -r["cost"])
    outputs = {"method": method, "base": base, "vnm": round(vnm, 2), "rvc_pct": round(rvc, 2),
               "threshold_pct": threshold, "qualifies": qualifies, "headroom": round(headroom, 2),
               "rvc_if_unknowns_proven_pct": round(best_case, 2), "components": rows, "top_non_originating": drivers[:5]}
    p = data.get("parties") or {}
    draft = "\n".join([
        f"# USMCA origin worksheet: {data['part_number']} {data.get('description', '')}".strip(),
        f"Method: {method.replace('_', ' ')} | Base ${base:,.2f} | Non-originating ${vnm:,.2f} | "
        f"RVC **{rvc:.1f}%** vs threshold {threshold:.0f}% -> {'meets' if qualifies else 'does NOT meet'}", "",
        md_table(["Component", "Cost", "Country", "Status"], [[r["component"], f"${r['cost']:,.2f}", r["country"], r["status"]] for r in rows]),
        "", "## DRAFT certification of origin data elements (not valid until reviewed and signed)",
        f"1. Certifier: {p.get('certifier', '[importer / exporter / producer]')}",
        f"2. Certifier name, address, contact: {p.get('certifier_details', '[to complete]')}",
        f"3. Exporter: {p.get('exporter', '[to complete]')}",
        f"4. Producer: {p.get('producer', '[to complete]')}",
        f"5. Importer: {p.get('importer', '[to complete]')}",
        f"6. Description and HS tariff classification: {data.get('description', '[description]')}, HTS {data.get('hts', '[to confirm]')}",
        "7. Origin criterion: [to confirm with trade counsel]",
        f"8. Blanket period: {data.get('blanket_period', '[from - to]')}",
        "9. Authorized signature and date: [authorized person]",
    ])
    system = "You write a short internal memo summarizing a USMCA regional value content worksheet for a supplier's management." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
