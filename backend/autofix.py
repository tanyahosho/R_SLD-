"""Suggested fixes for validation errors, so the user can generate in one click.

Works on the SLD dict, mirrors the checks in validator.py, and never invents
loads beyond one spare feeder. Errors it cannot fix are returned as `remaining`.
"""
from __future__ import annotations

import math
from typing import Any

from pydantic import ValidationError

from schema import SLD, options, rules
from validator import validate

MAX_PASSES = 4


def _acb_min() -> int:
    return rules()["validation"]["acb_min_rating_a"]


def _standard_ratings() -> list[int]:
    o = options()
    return sorted(set(o["incomer_ratings"]) | set(o["busbar_ratings"]))


def _pick(need: float) -> int:
    """Smallest standard rating >= need (largest one if nothing is big enough)."""
    std = _standard_ratings()
    return next((r for r in std if r >= need), std[-1])


def _breaker_for(rating: int) -> str:
    return "ACB" if rating >= _acb_min() else "MCCB"


def _loads(data: dict[str, Any], bus: str | None) -> list[dict[str, Any]]:
    return [s for s in data["sections"] if s["type"] in ("OUTGOING", "MOTOR_FEEDER")
            and (bus is None or s["busbar_section"] == bus)]


def _need(data: dict[str, Any], bus: str | None) -> float:
    """Incomer rating that clears the feeder, motor and diversity checks for a bus."""
    loads = _loads(data, bus)
    feeders = [f["rating_a"] for s in loads for f in s.get("feeders") or []]
    flc = rules()["motor"]["flc_per_kw"]
    motors = [m["kw"] * flc for s in loads for m in s.get("motors") or []]
    factor = rules()["validation"]["outgoing_sum_factor"]
    return max([*feeders, *motors, math.ceil(sum(feeders) / factor), 1])


def _busbar(data: dict[str, Any], bus_id: str) -> dict[str, Any]:
    return next(b for b in data["busbar_sections"] if b["id"] == bus_id)


def _set_incomer_rating(p: dict[str, Any], rating: int) -> None:
    if p.get("trip_a") in (None, p["rating_a"]):  # trip followed the frame: keep it following
        p["trip_a"] = rating
    p["rating_a"] = rating
    p["ct_ratio"] = f"{rating}/{rules()['ct_secondary']}"
    if p.get("breaker") == "ACB" and rating < _acb_min():
        p["breaker"] = "MCCB"


def _fix_once(data: dict[str, Any], fixes: list[str]) -> bool:
    """Apply one round of fixes. Returns True if anything changed."""
    before = len(fixes)
    secs = data["sections"]
    bus_ids = [b["id"] for b in data["busbar_sections"]]
    single_phase = data["supply"]["voltage"] == "230V_1PH"
    max_poles = 2 if single_phase else 4

    # 1. Poles on a 1Ph supply
    if single_phase:
        for s in secs:
            p = s.get("params") or {}
            if s["type"] in ("INCOMER", "BUS_COUPLER") and p.get("poles", 0) > 2:
                fixes.append(f"{s['id']}: poles {p['poles']}P -> 2P for the 230V 1Ph supply.")
                p["poles"] = 2
            for f in s.get("feeders") or []:
                if f["poles"] > 2:
                    fixes.append(f"{f['id']}: poles {f['poles']}P -> 2P for the 230V 1Ph supply.")
                    f["poles"] = 2

    # 1b. Trip setting AT above the frame AF -> same as the frame
    for s in secs:
        devs = [s["params"]] if s["type"] in ("INCOMER", "BUS_COUPLER") and s.get("params") else []
        for d in [*devs, *(s.get("feeders") or [])]:
            if d.get("trip_a") and d["trip_a"] > d["rating_a"]:
                who = d.get("id") or s["id"]
                fixes.append(f"{who}: trip {d['trip_a']}AT -> {d['rating_a']}AT (cannot be above the frame).")
                d["trip_a"] = d["rating_a"]

    # 1c. Two busbars but one has nothing on it -> one busbar, everything on it
    if len(bus_ids) == 2:
        used = {s["busbar_section"] for s in secs if s["type"] not in ("BUS_COUPLER", "OTHER")}
        empty = [b for b in bus_ids if b not in used]
        if empty:
            keep = "BS1"
            data["busbar_sections"] = [dict(_busbar(data, bus_ids[0]), id=keep)]
            data["sections"] = secs = [dict(s, busbar_section=keep) for s in secs if s["type"] != "BUS_COUPLER"]
            fixes.append(f"Busbar {empty[0]} had nothing on it: changed to 1 busbar section, removed the bus coupler.")
            bus_ids = [keep]

    # 1d. Star-Delta on a small motor -> DOL
    dol_max = rules()["motor"]["auto_dol_max_kw"]
    for s in secs:
        for m in s.get("motors") or []:
            if m["starter"] == "STAR_DELTA" and m["kw"] <= dol_max:
                fixes.append(f"{m['id']}: Star-Delta -> DOL ({m['kw']:g} kW is up to {dol_max:g} kW).")
                m["starter"] = "DOL"

    # 2. Bus coupler on a single busbar
    couplers = [s for s in secs if s["type"] == "BUS_COUPLER"]
    if len(bus_ids) == 1 and couplers:
        data["sections"] = secs = [s for s in secs if s["type"] != "BUS_COUPLER"]
        fixes.append("Removed the bus coupler (there is only 1 busbar section).")
        couplers = []

    # 3. Feeder needed before incomer sizing makes sense
    if not any(s.get("feeders") or s.get("motors") for s in _loads(data, None)):
        mccb = min(options()["feeder_ratings"].get("MCCB") or [63])
        f_ids = [f["id"] for s in secs for f in s.get("feeders") or []]
        n = max([int(i[1:]) for i in f_ids if i[1:].isdigit()] + [0]) + 1
        secs.append({"id": "NEW", "type": "OUTGOING", "name": "", "busbar_section": bus_ids[0], "params": None,
                     "feeders": [{"id": f"F{n}", "type": "MCCB", "rating_a": mccb, "poles": max_poles,
                                  "load_name": "Spare"}], "motors": []})
        fixes.append(f"Added an Outgoing section with 1 x MCCB {mccb}A Spare feeder (change it later if needed).")

    # 4. Missing incomer: one on the first bus. With 2 buses the coupler (step 5)
    #    feeds the other one, which also clears "Busbar X has no incomer".
    incomers = [s for s in secs if s["type"] == "INCOMER"]
    for bus in ([] if incomers else [bus_ids[0]]):
        bb = _busbar(data, bus)
        need = _need(data, None if len(bus_ids) == 2 else bus)
        rating = bb["rating_a"] if bb["rating_a"] >= need else _pick(need)
        params = {"breaker": _breaker_for(rating), "rating_a": rating, "poles": max_poles,
                  "ct_ratio": f"{rating}/{rules()['ct_secondary']}", "mfm": True, "lamps": True, "spd": True}
        idx = next((i for i, s in enumerate(secs) if s["busbar_section"] == bus), 0)
        secs.insert(idx, {"id": "NEW", "type": "INCOMER", "name": "", "busbar_section": bus, "params": params,
                          "feeders": [], "motors": []})
        fixes.append(f"Added a {rating}A {params['breaker']} {max_poles}P Incoming on {bus}.")
    incomers = [s for s in secs if s["type"] == "INCOMER"]

    # 5. Two busbars without a coupler
    if len(bus_ids) == 2 and not couplers and incomers:
        rating = max(s["params"]["rating_a"] for s in incomers)
        params = {"breaker": _breaker_for(rating), "rating_a": rating, "poles": max_poles}
        last_bs1 = max((i for i, s in enumerate(secs) if s["busbar_section"] == bus_ids[0]), default=-1)
        secs.insert(last_bs1 + 1, {"id": "NEW", "type": "BUS_COUPLER", "name": "", "busbar_section": bus_ids[0],
                                   "params": params, "feeders": [], "motors": []})
        fixes.append(f"Added a {rating}A {params['breaker']} Bus Coupler between {bus_ids[0]} and {bus_ids[1]}.")
        couplers = [s for s in secs if s["type"] == "BUS_COUPLER"]

    # 6. Incomer sizing, breaker type and busbar size
    for s in incomers:
        p = s["params"]
        need = _need(data, None if couplers else s["busbar_section"])
        if p["rating_a"] < need:
            old = p["rating_a"]
            _set_incomer_rating(p, _pick(need))
            fixes.append(f"{s['id']}: Incoming {old}A -> {p['rating_a']}A {p['breaker']} to carry the connected load.")
        if p["breaker"] == "ACB" and p["rating_a"] < _acb_min():
            p["breaker"] = "MCCB"
            fixes.append(f"{s['id']}: ACB -> MCCB (ACBs start at {_acb_min()}A).")
        bb = _busbar(data, s["busbar_section"])
        if bb["rating_a"] < p["rating_a"]:
            new = _pick(p["rating_a"])
            fixes.append(f"Busbar {bb['id']}: {bb['rating_a']}A -> {new}A to match the Incoming.")
            bb["rating_a"] = new

    for s in couplers:
        p = s["params"]
        if p["breaker"] == "ACB" and p["rating_a"] < _acb_min():
            p["breaker"] = "MCCB"
            fixes.append(f"{s['id']}: bus coupler ACB -> MCCB (ACBs start at {_acb_min()}A).")

    # Keep section ids S1..Sn in drawing order
    for i, s in enumerate(secs, 1):
        s["id"] = f"S{i}"
    return len(fixes) > before


def suggest(sld: SLD) -> dict[str, Any] | None:
    """Fixed SLD + list of changes, or None if nothing could be fixed."""
    data = sld.model_dump()
    fixes: list[str] = []
    try:
        # Each pass only changes what is wrong, so this also covers fixable warnings
        for _ in range(MAX_PASSES):
            if not _fix_once(data, fixes):
                break
        fixed = SLD.model_validate(data)
    except (ValidationError, KeyError, ValueError):
        return None
    if not fixes:
        return None
    return {"sld": fixed.model_dump(), "fixes": fixes, "remaining": validate(fixed).errors}
