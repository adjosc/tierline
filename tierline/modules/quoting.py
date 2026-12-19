"""1. RFQ quoting assistant.

Reads an RFQ (email text plus any fields the estimator already knows), pulls out
part number, material, quantities, stock size, tightest tolerance, finish and dates,
estimates cost per quantity break from the shop's own rates (rules/shop.json),
compares with similar past quotes, scores go / no-go, and drafts the quote letter.

Cycle times are estimates unless the estimator gives them. Every quote is a draft
for the estimator to confirm; nothing is sent.
"""

from __future__ import annotations

import math
import re
from datetime import timedelta

from ..checks import Finding
from ..llm import LLM, LLMError
from .base import NO_INVENT, finish, load_rules, md_table, num, parse_date, parse_json_block, today
from .schema import coerce_lenient

KEY, RANK, TITLE = "quoting", 1, "RFQ quoting assistant"
DESCRIPTION = "Turns an RFQ into a priced draft quote with assumptions, risks and a go / no-go score."

PART_SCHEMA = {
    "part_number": "str", "revision": "str", "material": "str", "finish": "str",
    "quantities": ["int[1,10000000]"], "annual_usage": "int[0,1000000000]",
    "tightest_tolerance_in": "num[0,10]", "need_by": "date", "quote_due": "date",
    "stock": {"shape": "str", "dims_in": ["num[0,1000]"], "dia_in": "num[0,1000]", "length_in": "num[0,1000]"},
    "operations": [{"machine!": "str", "cycle_min": "num[0,100000]", "setup_hr": "num[0,1000]"}],
}
SCHEMA = {
    "rfq_text": "str", "today": "date", "margin_pct": "num[0,90]", "part": PART_SCHEMA,
    "history": [{"part_number": "str", "material": "str", "volume_in3": "num[0,1000000]", "qty": "num[0,1000000000]",
                 "unit_price": "num[0,1000000000]", "won": "bool"}],
}

DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})"


def _alias_match(text: str, table: dict) -> str | None:
    low = text.lower()
    pairs = sorted(((a.lower(), name) for name, v in table.items() for a in v.get("aliases", []) + [name]),
                   key=lambda p: -len(p[0]))
    for alias, name in pairs:
        if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", low):
            return name
    return None


def extract(text: str, shop: dict) -> dict:
    """Rules-based extraction from free RFQ text."""
    t = text or ""
    out: dict = {}
    m = re.search(r"(?:p/n|part\s*(?:no\.?|number|#)|\bpn\b)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-.]{2,})", t, re.I)
    if m:
        out["part_number"] = m.group(1).rstrip(".")
    m = re.search(r"\brev(?:ision)?\.?\s*[:#]?\s*([A-Z0-9]{1,3})\b", t, re.I)
    if m:
        out["revision"] = m.group(1).upper()
    m = re.search(r"(?:qty|quantit(?:y|ies))\s*[:\-]?\s*((?:\d[\d,]*\s*(?:pcs|pieces|ea)?\s*(?:,|/|and|&)?\s*)+)", t, re.I)
    if m:
        qs = sorted({int(q.replace(",", "")) for q in re.findall(r"\d[\d,]*", m.group(1)) if q.replace(",", "").isdigit()})
        out["quantities"] = [q for q in qs if q > 0]
    m = re.search(r"\bEAU\b\D{0,10}(\d[\d,]*)", t, re.I)
    if m:
        out["annual_usage"] = int(m.group(1).replace(",", ""))
    mat = _alias_match(t, shop.get("materials", {}))
    if mat:
        out["material"] = mat
    fin = _alias_match(t, shop.get("finishes", {}))
    if fin:
        out["finish"] = fin
    tols = [float(x) for x in re.findall(r"(?:±|\+/-|\+-)\s*(\d*\.\d+)", t)]
    if tols:
        out["tightest_tolerance_in"] = min(tols)
    m = re.search(r"(?:Ø|dia(?:meter)?\.?)\s*(\d+(?:\.\d+)?)\s*(?:\"|in\.?)?\s*(?:[xX×]|by)\s*(\d+(?:\.\d+)?)", t, re.I)
    if m:
        out["stock"] = {"shape": "round", "dia_in": float(m.group(1)), "length_in": float(m.group(2))}
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|in\.?)?\s*[xX×]\s*(\d+(?:\.\d+)?)\s*(?:\"|in\.?)?\s*[xX×]\s*(\d+(?:\.\d+)?)", t)
        if m:
            out["stock"] = {"shape": "block", "dims_in": [float(m.group(i)) for i in (1, 2, 3)]}
    m = re.search(r"quotes?\s+due\D{0,15}" + DATE, t, re.I)
    if m:
        out["quote_due"] = m.group(1)
    m = re.search(r"(?:need(?:ed)?|deliver(?:y|ed)?|ship|required)\s*(?:by|date)?\D{0,15}" + DATE, t, re.I)
    if m:
        out["need_by"] = m.group(1)
    return out


EXTRACT_SYSTEM = ("You read a manufacturing RFQ and return JSON only, with any of these keys you can find: "
                  "part_number, revision, material, quantities (list of integers), finish, "
                  "tightest_tolerance_in (number), stock ({shape:'block', dims_in:[l,w,h]} or "
                  "{shape:'round', dia_in, length_in}), need_by (YYYY-MM-DD), quote_due (YYYY-MM-DD). "
                  "Leave a key out if the RFQ does not state it. Never guess.")


def _volume(stock: dict) -> float:
    if not stock:
        return 0.0
    if stock.get("shape") == "round":
        return math.pi * (num(stock.get("dia_in"), 0) / 2) ** 2 * num(stock.get("length_in"), 0)
    d = stock.get("dims_in") or [0, 0, 0]
    return num(d[0], 0) * num(d[1], 0) * num(d[2], 0)


def _default_ops(stock: dict, vol: float, tol: float | None) -> list[dict]:
    tight = tol is not None and tol < 0.001
    factor = 1.3 if tight else 1.0
    if stock.get("shape") == "round":
        main = {"machine": "cnc_lathe", "cycle_min": round((4 + 0.6 * vol) * factor, 1), "setup_hr": 1.5}
    else:
        main = {"machine": "cnc_mill_3axis", "cycle_min": round((6 + 0.8 * min(vol, 200)) * factor, 1), "setup_hr": 2.0}
    return [{"machine": "saw", "cycle_min": 1.0, "setup_hr": 0.25}, main,
            {"machine": "deburr", "cycle_min": 1.5, "setup_hr": 0.0},
            {"machine": "inspection", "cycle_min": 3.0 if tight else 2.0, "setup_hr": 0.0}]


def run(data: dict, cfg, llm: LLM):
    shop = load_rules(cfg, "shop.json")
    findings: list[Finding] = []
    rfq_text = data.get("rfq_text", "")
    ext = extract(rfq_text, shop)
    if llm.enabled and rfq_text:
        try:
            got = parse_json_block(llm.complete(EXTRACT_SYSTEM, rfq_text, 800)) or {}
            for k, v in (got.items() if isinstance(got, dict) else []):
                ext.setdefault(k, v)  # rules-based values win; the model only fills gaps
        except LLMError as exc:
            findings.append(Finding("MODEL_UNAVAILABLE", "info", "model", f"Model extraction skipped: {exc}"))
    ext, dropped = coerce_lenient(ext, PART_SCHEMA)  # text / model values that don't make sense are dropped
    for msg in dropped:
        findings.append(Finding("EXTRACTED_VALUE_IGNORED", "warning", "rfq", f"Ignored a value read from the RFQ: {msg}."))
    part = {**ext, **(data.get("part") or {})}  # estimator overrides win over extraction
    now = today(data)
    stock_in = part.get("stock") or {}
    if stock_in.get("shape") != "round" and stock_in.get("dims_in") is not None and len(stock_in["dims_in"]) != 3:
        findings.append(Finding("STOCK_DIMS_INVALID", "error", "material", "Block stock needs exactly 3 dimensions (L x W x H)."))
        part["stock"] = {}

    for key, label in (("part_number", "part number"), ("revision", "drawing revision")):
        if not part.get(key):
            findings.append(Finding("MISSING_" + key.upper(), "warning", "rfq", f"No {label} found in the RFQ.",
                                    "Ask the buyer to confirm."))
    material = part.get("material")
    mat = shop.get("materials", {}).get(material or "")
    if not mat:
        findings.append(Finding("MATERIAL_UNKNOWN", "error", "material",
                                f"Material {'not stated' if not material else repr(material) + ' is not in the shop price list'}; material cost not priced.",
                                "Add it to rules/shop.json or confirm with the buyer."))
    stock = part.get("stock") or {}
    vol = _volume(stock)
    if vol <= 0:
        findings.append(Finding("STOCK_SIZE_MISSING", "error", "material",
                                "No stock or envelope size found; material and machining time cannot be estimated.",
                                "Add stock size from the drawing."))
    else:
        dims = sorted(stock.get("dims_in") or [stock.get("dia_in", 0), stock.get("dia_in", 0), stock.get("length_in", 0)], reverse=True)
        env = sorted(shop.get("capabilities", {}).get("max_envelope_in", [999, 999, 999]), reverse=True)
        if any(num(d, 0) > e for d, e in zip(dims, env)):
            findings.append(Finding("ENVELOPE_TOO_LARGE", "error", "capability",
                                    f"Part envelope {dims} in exceeds machine envelope {env} in."))
    quantities = [int(q) for q in (part.get("quantities") or []) if num(q)]
    if not quantities:
        quantities = [10, 50, 100]
        findings.append(Finding("QTY_ASSUMED", "warning", "rfq", "No quantities found; priced at 10 / 50 / 100 as placeholders."))
    tol = num(part.get("tightest_tolerance_in"))
    min_tol = shop.get("capabilities", {}).get("min_tolerance_in", 0.0005)
    if tol is not None and tol < min_tol:
        findings.append(Finding("TOLERANCE_BEYOND_CAPABILITY", "error", "capability",
                                f"Tightest tolerance ±{tol} in is below the shop's capability of ±{min_tol} in.",
                                "No-quote, outsource the operation, or ask for a tolerance review."))
    elif tol is not None and tol < 0.001:
        findings.append(Finding("TIGHT_TOLERANCE", "warning", "capability",
                                f"Tight tolerance ±{tol} in: extra cycle time and inspection were added."))

    finish_name = part.get("finish")
    fin = shop.get("finishes", {}).get(finish_name or "") if finish_name else None
    if finish_name and not fin:
        findings.append(Finding("FINISH_UNKNOWN", "warning", "finish", f"Finish '{finish_name}' has no price in rules/shop.json; not included."))

    ops = part.get("operations")
    if not ops:
        ops = _default_ops(stock, vol, tol) if vol > 0 else []
        if ops:
            findings.append(Finding("CYCLE_TIME_ESTIMATED", "warning", "estimate",
                                    "Cycle and setup times are rough estimates from part size. The estimator must confirm them."))
    rates = shop.get("machine_rates_per_hr", {})
    for op in ops:
        if op.get("machine") not in rates:
            findings.append(Finding("RATE_MISSING", "error", "estimate", f"No hourly rate for machine '{op.get('machine')}'."))

    margin = num(data.get("margin_pct"), shop.get("margin_pct", 25)) / 100
    scrap = shop.get("material_scrap_pct", 10) / 100
    material_each = vol * mat["density_lb_in3"] * mat["price_per_lb"] * (1 + scrap) if mat else 0.0
    run_each = sum(num(o.get("cycle_min"), 0) / 60 * rates.get(o.get("machine"), 0) for o in ops)
    setup_total = sum(num(o.get("setup_hr"), 0) * rates.get(o.get("machine"), 0) for o in ops)
    setup_total += shop.get("first_article_hours", 1.0) * rates.get("inspection", 0)
    breaks = []
    for q in quantities:
        finish_each = (fin["per_part"] + fin["lot_charge"] / q) if fin else 0.0
        cost = material_each + run_each + finish_each + setup_total / q
        price = cost / (1 - margin) if margin < 1 else cost
        breaks.append({"qty": q, "unit_cost": round(cost, 2), "unit_price": round(price, 2),
                       "extended_price": round(price * q, 2)})

    lead = shop.get("standard_lead_days", 15) + (fin.get("lead_days", 0) if fin else 0)
    need_by = parse_date(part.get("need_by"), "need_by") if part.get("need_by") else None
    if need_by:
        if need_by < now:
            findings.append(Finding("NEED_DATE_PASSED", "error", "schedule", f"Requested date {need_by} has already passed."))
        elif now + timedelta(days=lead) > need_by:
            findings.append(Finding("LEAD_TIME_SHORT", "warning", "schedule",
                                    f"Standard lead time is {lead} days ({now + timedelta(days=lead)}); buyer wants {need_by}.",
                                    "Quote an expedite charge or a realistic date."))

    history = data.get("history") or []
    similar = []
    for h in history:
        hv = num(h.get("volume_in3"), 0)
        if h.get("material") == material and vol and hv and 0.6 <= hv / vol <= 1.4:
            similar.append(h)
    if similar and breaks:
        ref = min(similar, key=lambda h: abs(num(h.get("qty"), 0) - breaks[0]["qty"]))
        ours = next((b for b in breaks if b["qty"] == ref.get("qty")), breaks[0])
        hp = num(ref.get("unit_price"), 0)
        if hp:
            diff = (ours["unit_price"] - hp) / hp
            sev = "warning" if abs(diff) > 0.3 else "info"
            findings.append(Finding("PRICE_VS_HISTORY", sev, "estimate",
                                    f"Similar past job {ref.get('part_number')} quoted ${hp:.2f} at qty {ref.get('qty')} "
                                    f"({'won' if ref.get('won') else 'lost'}); this quote is {diff:+.0%}."))

    score = 100
    for f in findings:
        score -= {"TOLERANCE_BEYOND_CAPABILITY": 45, "ENVELOPE_TOO_LARGE": 45, "NEED_DATE_PASSED": 30,
                  "LEAD_TIME_SHORT": 15, "MATERIAL_UNKNOWN": 15, "STOCK_SIZE_MISSING": 20,
                  "QTY_ASSUMED": 10, "FINISH_UNKNOWN": 5}.get(f.code, 0)
        if f.code == "PRICE_VS_HISTORY" and f.severity == "warning":
            score -= 15  # far from what this customer paid before: lower odds of winning
    score = max(score, 0)
    decision = "quote" if score >= 70 else "quote with clarifications" if score >= 45 else "no-quote"

    questions = [f.message for f in findings if f.code in
                 ("MISSING_PART_NUMBER", "MISSING_REVISION", "MATERIAL_UNKNOWN", "STOCK_SIZE_MISSING", "QTY_ASSUMED", "LEAD_TIME_SHORT")]
    valid_until = now + timedelta(days=shop.get("quote_valid_days", 30))
    outputs = {"extracted": ext, "part": part, "volume_in3": round(vol, 2), "operations": ops,
               "material_each": round(material_each, 2), "run_each": round(run_each, 2),
               "setup_total": round(setup_total, 2), "quantity_breaks": breaks, "lead_days": lead,
               "go_score": score, "recommendation": decision, "similar_jobs": similar,
               "valid_until": str(valid_until)}

    rows = [[b["qty"], f"${b['unit_price']:,.2f}", f"${b['extended_price']:,.2f}"] for b in breaks]
    draft = "\n".join([
        f"Subject: Quote for {part.get('part_number', '[part number]')} rev {part.get('revision', '[rev]')}", "",
        "Thank you for the opportunity to quote. Pricing below is based on the RFQ and drawing as received.", "",
        md_table(["Quantity", "Unit price", "Extended"], rows), "",
        f"- Material: {material or '[to confirm]'}" + (f", finish: {finish_name}" if finish_name else ""),
        f"- Lead time: {lead} days after receipt of order",
        f"- Quote valid until {valid_until}. FOB our dock, net 30.",
        "", "Clarifications:" if questions else "",
        *[f"- {q}" for q in questions], "",
        f"[Internal - remove before sending] Recommendation: {decision} (score {score}/100).",
    ])
    system = ("You write short, professional quote letters for a CNC job shop to an automotive buyer. "
              "Keep the price table exactly as given and keep the internal line at the end." + NO_INVENT)
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
