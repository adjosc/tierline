"""4. EDI release change alerts (ANSI X12 830 planning schedule / 862 shipping schedule).

Parses the customer's release, compares it with the previous one, and flags what a
scheduler must act on: changes inside the firm window, shortages against on-hand
plus capacity, past-due requirements, CUM mismatches and unknown part numbers.
Drafts the email to the buyer. It never sends an ASN or confirms anything.
"""

from __future__ import annotations

import math
from datetime import timedelta

from ..checks import Finding
from .base import NO_INVENT, InputError, finish, md_table, num, parse_date, require, today

KEY, RANK, TITLE = "edi_release", 4, "EDI release change alerts"
DESCRIPTION = "Reads 830/862 releases, compares with the last one and flags firm-zone changes, shortages and CUM errors."
SCHEMA = {"current!": "str", "previous": "str", "today": "date", "firm_days": "int[0,365]",
          "change_threshold_pct": "num[0,1000]", "on_hand": {"__map__": "num"},
          "weekly_capacity": {"__map__": "num[0,1000000000]"}, "our_shipped_cum": {"__map__": "num"},
          "in_transit": {"__map__": "num"}}


def parse_x12(text: str) -> dict:
    t = (text or "").strip()
    if not t:
        raise InputError("Empty EDI release")
    if t.startswith("ISA") and len(t) > 105:
        sep, term = t[3], t[105]
    else:
        sep, term = "*", "~"
    segs = [s.strip() for s in t.replace("\r", "").split(term) if s.strip()]
    if term != "\n":
        segs = [s.replace("\n", "") for s in segs]
    doc = {"type": None, "release": None, "parts": {}}
    part = None
    for seg in segs:
        el = seg.split(sep)
        tag = el[0]
        if tag == "ST":
            doc["type"] = el[1] if len(el) > 1 else None
        elif tag in ("BFR", "BSS") and len(el) > 3:
            doc["release"] = el[3] if tag == "BFR" else el[2]
        elif tag == "LIN":
            part = None
            for i in range(1, len(el) - 1):
                if el[i] == "BP":
                    part = el[i + 1]
                    break
            if part:
                doc["parts"].setdefault(part, {"requirements": [], "cum_received": None})
        elif tag == "SHP" and part and len(el) > 2 and el[1] == "02":
            doc["parts"][part]["cum_received"] = num(el[2])
        elif tag == "FST" and part and len(el) > 4:
            d = parse_date(el[4], "FST date")
            doc["parts"][part]["requirements"].append(
                {"date": d, "qty": num(el[1], 0), "type": {"C": "firm", "D": "planning", "A": "immediate"}.get(el[2], el[2])})
    if not doc["parts"]:
        raise InputError("No LIN/FST requirements found. Is this an 830 or 862?")
    for p in doc["parts"].values():
        p["requirements"].sort(key=lambda r: r["date"])
    return doc


def run(data: dict, cfg, llm):
    require(data, "current")
    now = today(data)
    cur = parse_x12(data["current"])
    prev = parse_x12(data["previous"]) if data.get("previous") else None
    firm_end = now + timedelta(days=int(data.get("firm_days", 14)))
    threshold = num(data.get("change_threshold_pct"), 20) / 100
    inventory = data.get("on_hand") or {}
    capacity = data.get("weekly_capacity") or {}
    shipped = data.get("our_shipped_cum") or {}
    in_transit = data.get("in_transit") or {}
    findings: list[Finding] = []
    changes, shortages = [], []

    for part, info in cur["parts"].items():
        reqs = info["requirements"]
        if part not in inventory and part not in capacity:
            findings.append(Finding("UNKNOWN_PART", "warning", part, f"{part} is not in the on-hand or capacity data. New part or typo?"))
        for r in reqs:
            if r["date"] < now and r["qty"] > 0:
                findings.append(Finding("PAST_DUE", "warning", part, f"{part}: {r['qty']:.0f} pcs dated {r['date']} are past due."))
        if prev and part in prev["parts"]:
            old = {r["date"]: r["qty"] for r in prev["parts"][part]["requirements"]}
            new = {r["date"]: r["qty"] for r in reqs}
            for d in sorted(set(old) | set(new)):
                o, n = old.get(d, 0), new.get(d, 0)
                if o == n or d < now:
                    continue
                pct = (n - o) / o if o else 1.0
                if abs(pct) < threshold and o:
                    continue
                in_firm = d <= firm_end
                changes.append({"part": part, "date": str(d), "old": o, "new": n, "change_pct": round(pct * 100), "firm_window": in_firm})
                if in_firm:
                    findings.append(Finding("FIRM_ZONE_CHANGE", "warning", part,
                                            f"{part} on {d}: {o:.0f} -> {n:.0f} pcs ({pct:+.0%}) inside the {data.get('firm_days', 14)}-day firm window.",
                                            "Confirm capacity and material, or push back with the buyer."))
            ot, nt = sum(old.values()), sum(new.values())
            if ot and abs(nt - ot) / ot >= threshold:
                findings.append(Finding("HORIZON_CHANGE", "info", part, f"{part}: total demand {ot:.0f} -> {nt:.0f} pcs ({(nt - ot) / ot:+.0%})."))
        elif prev:
            findings.append(Finding("NEW_PART_ON_RELEASE", "info", part, f"{part} was not on the previous release."))

        cr = info["cum_received"]
        if cr is not None and part in shipped:
            diff = num(shipped[part], 0) - num(in_transit.get(part), 0) - cr
            if abs(diff) > 0:
                findings.append(Finding("CUM_MISMATCH", "error", part,
                                        f"{part}: customer shows CUM received {cr:.0f}, our shipped CUM minus in-transit is {cr + diff:.0f} ({diff:+.0f}).",
                                        "Reconcile before the next ship; CUM errors cause over or under shipments."))

        if part in inventory or part in capacity:
            onhand, cap = num(inventory.get(part), 0), num(capacity.get(part), 0)
            cum_req = 0.0
            for r in reqs:
                cum_req += r["qty"]
                weeks = max(0, math.floor((r["date"] - now).days / 7))
                avail = onhand + cap * weeks
                if cum_req > avail:
                    short = cum_req - avail
                    shortages.append({"part": part, "date": str(r["date"]), "short_qty": round(short)})
                    sev = "error" if r["date"] <= firm_end else "warning"
                    findings.append(Finding("SHORTAGE", sev, part,
                                            f"{part}: short {short:.0f} pcs by {r['date']} (needed {cum_req:.0f}, on hand + capacity {avail:.0f})."))
                    break

    outputs = {"type": cur["type"], "release": cur["release"], "firm_window_end": str(firm_end),
               "parts": {p: {"cum_received": v["cum_received"],
                             "requirements": [{**r, "date": str(r["date"])} for r in v["requirements"]]}
                         for p, v in cur["parts"].items()},
               "changes": changes, "shortages": shortages}
    action_lines = [f"- {f.message}" for f in findings if f.severity in ("error", "warning")]
    draft = "\n".join([
        f"Subject: Release {cur['release'] or ''} ({cur['type']}) - items to confirm", "",
        "Hello,", "", "We reviewed the latest release and need to confirm the following:", "",
        *(action_lines or ["- No issues found; we will ship to the release as received."]), "",
        md_table(["Part", "Date", "Old", "New", "Change"], [[c["part"], c["date"], f"{c['old']:.0f}", f"{c['new']:.0f}", f"{c['change_pct']:+d}%"] for c in changes]) if changes else "",
        "", "Please confirm or advise. Thank you.", "", "[Internal: review before sending]",
    ])
    system = "You write a short, clear email from an auto parts supplier's scheduler to the customer's material buyer." + NO_INVENT
    return finish(KEY, TITLE, findings, outputs, draft, llm, system, draft)
