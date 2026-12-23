"""Other section of a panel (as in iSLD): mainbar, busbar, busduct header, testing, enclosure.

SIMPLE PROVISIONAL LOGIC, numbers in config/bom_rules.yaml -> other. To be replaced by the
iSLD lookup tables (AI_COSMOS_DIMENSION, AI_ENCLOSURE_COMPONENT_DIMENSION, AI_BUSBAR_LAYER_STEP).
"""
from __future__ import annotations

import math
from typing import Any

from schema import SLD, IncomerParams, OtherParams, rules, templates

DRAWN = ("INCOMER", "METERING", "BUS_COUPLER", "OUTGOING", "MOTOR_FEEDER")


def other_params(sld: SLD) -> OtherParams:
    """The panel's Other answers, or defaults when the panel has no Other section (old JSON, quick mode)."""
    s = next((s for s in sld.sections if s.type == "OTHER"), None)
    return s.params if s and isinstance(s.params, OtherParams) else OtherParams()  # type: ignore[return-value]


def _busbar_size(rating_a: int, material: str) -> dict[str, Any]:
    from bom_engine import busbar_size  # local import: bom_engine imports this module
    return busbar_size(rating_a, material)[0]


def other_details(sld: SLD) -> dict[str, Any]:
    """Everything the Other section stands for, worked out from the rest of the panel."""
    o = other_params(sld)
    cfg = rules()["other"]
    incomers = [s.params for s in sld.sections if isinstance(s.params, IncomerParams)]
    inc_max = max((p.rating_a for p in incomers), default=0)

    # Mainbar: the main horizontal bar, one per busbar section, rated as the busbar
    mainbars = []
    for bb in sld.busbar_sections:
        size = _busbar_size(bb.rating_a, bb.material)
        mainbars.append({"name": f"Mainbar {bb.id}", "rating_a": bb.rating_a, "width_mm": size["width"],
                         "size": size["label"], "material": bb.material})

    # Busbar: per busbar section, incoming rating and the outgoing (dropper) bar for the largest way
    busbars = []
    for bb in sld.busbar_sections:
        inc = max((s.params.rating_a for s in sld.sections
                   if isinstance(s.params, IncomerParams) and s.busbar_section == bb.id), default=inc_max)
        ways = [f.rating_a for s in sld.sections if s.busbar_section == bb.id for f in s.feeders]
        ways += [math.ceil(m.kw * rules()["motor"]["flc_per_kw"]) for s in sld.sections
                 if s.busbar_section == bb.id for m in s.motors]
        out_a = max(ways, default=0)
        out_size = _busbar_size(out_a, bb.material)["label"] if out_a else "-"
        busbars.append({"name": f"Busbar {bb.id}", "incoming_amp_rating": inc, "outgoing_busbar": out_size,
                        "outgoing_amp_rating": out_a})

    # Busduct header (asked)
    header = {"needed": o.header, "cross_sectional_area_mmsq": o.header_csa if o.header else 0,
              "quantity": o.header_qty if o.header else 0, "description": o.header_desc if o.header else ""}

    # Testing: counted from the drawing
    feeders = [f for s in sld.sections for f in [*s.feeders, *s.motors]]
    ef_ocr = sum(1 for f in feeders if "PROTECTION" in f.extras)
    ef_ocr += sum(1 for p in incomers if p.protection and p.breaker in ("ACB", "MCCB") and (p.has("OC") or p.has("EF")))
    elr = sum(1 for f in feeders if "ELR" in f.extras)
    testing = {"EF": 0, "OCR": 0, "EF_OCR": ef_ocr, "ELR": elr}

    # Enclosure
    poles = sum(p.poles for p in incomers) + sum(f.poles for s in sld.sections for f in s.feeders)
    poles += sum(3 for s in sld.sections for _ in s.motors)
    has_acb = any(p.breaker == "ACB" for p in incomers)
    etype = o.enclosure_type
    if etype == "AUTO":
        etype = "COSMOS" if inc_max <= cfg["cosmos_max_incomer_a"] and not has_acb else "SWITCHBOARD_COLUMNAR"
    drawn = [s for s in sld.sections if s.type in DRAWN]
    cubicles = len(incomers) + sum(1 for s in drawn if s.type == "BUS_COUPLER") + len(feeders)
    if etype == "COSMOS":
        rows = max(1, math.ceil(poles / cfg["cosmos_poles_per_row"]))
        dims = next((d for d in cfg["cosmos_dimensions"] if d["rows"] >= rows), cfg["cosmos_dimensions"][-1])
        columns = 1
        h, w, d = dims["height_mm"], dims["width_mm"], dims["depth_mm"]
        note = f"{rows} row(s)"
    else:
        columns = max(1, len(drawn))
        h = cfg["columnar_height_mm"]
        w = sum(templates()[s.type]["width_mm"] for s in drawn) or 600
        d = cfg["columnar_depth_mm"]
        note = f"{columns} column(s)"
    enclosure = {"enclosure_type": etype, "wp_normal": o.wp_normal, "total_height_mm": h, "total_width_mm": w,
                 "total_depth_mm": d, "total_columns": columns, "total_cubicles": cubicles, "total_poles": poles,
                 "note": note}
    return {"mainbars": mainbars, "busbars": busbars, "busduct_header": header, "testing": testing,
            "enclosure": enclosure}
