"""Wizard answers -> SLD JSON, in plain code (no LLM)."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from schema import SLD, new_drawing_no, options, templates

OUTPUT_DIR = Path(__file__).parent / "output"


def next_drawing_no() -> str:
    """OL-YYYYMMDD-NNN, NNN = drawings already generated today + 1."""
    prefix = new_drawing_no(1)[:-3]
    used = {p.stem.split("_")[0] for p in OUTPUT_DIR.glob(f"{prefix}*")}
    return new_drawing_no(len(used) + 1)


def _section_name(sec: dict[str, Any]) -> str:
    """'Lighting Feeders' when all groups share one load, else the template name."""
    if sec.get("name"):
        return sec["name"]
    loads = {g.get("load_name") for g in sec.get("groups", [])}
    if len(loads) == 1 and sec["type"] in ("OUTGOING", "MOTOR_FEEDER"):
        return f"Outgoing – {loads.pop()}"  # the panel's Outgoing section, named by its load
    return templates()[sec["type"]]["default_name"]


def build_sld(state: dict[str, Any]) -> SLD:
    """Build and parse the SLD from a finished wizard state. Raises pydantic errors."""
    a = state["answers"]
    two_bus = a.get("busbar_count") == 2
    bus_ids = ["BS1", "BS2"] if two_bus else ["BS1"]
    busbars = [{"id": b, "rating_a": int(a["busbar_rating"]), "material": a["material"], "neutral": a["neutral"]}
               for b in bus_ids]

    sections: list[dict[str, Any]] = []
    f_no = m_no = 0
    for i, sec in enumerate(state["sections"], 1):
        out: dict[str, Any] = {"id": f"S{i}", "type": sec["type"], "name": _section_name(sec),
                               "busbar_section": sec.get("busbar_section") or "BS1"}
        if sec["type"] == "OUTGOING":
            feeders = []
            for g in sec["groups"]:
                for _ in range(int(g.get("quantity", 1))):
                    f_no += 1
                    feeders.append({"id": f"F{f_no}", "type": g["type"], "rating_a": int(g["rating_a"]),
                                    "trip_a": int(g["trip_a"]) if g.get("trip_a") else None,
                                    "poles": int(g["poles"]), "load_name": g.get("load_name") or "Spare",
                                    "load_type": g.get("load_type") or "LOAD",
                                    "extras": list(g.get("extras") or [])})
            out["feeders"] = feeders
        elif sec["type"] == "MOTOR_FEEDER":
            motors = []
            for g in sec["groups"]:
                for _ in range(int(g.get("quantity", 1))):
                    m_no += 1
                    motors.append({"id": f"M{m_no}", "kw": float(g["kw"]), "starter": g["starter"],
                                   "load_name": g.get("load_name") or "Motor",
                                   "extras": list(g.get("extras") or [])})
            out["motors"] = motors
        else:
            out["params"] = dict(sec["params"])
        sections.append(out)

    sld = {
        "project": {"name": a.get("project_name") or "Untitled Panel",
                    "drawing_no": a.get("drawing_no") or next_drawing_no(),
                    "date": date.today().isoformat()},
        "page": {"size": a.get("page_size", "A4"), "orientation": a.get("orientation", "landscape")},
        "supply": {"source": a["source"], "voltage": a["voltage"]},
        "busbar_sections": busbars,
        "sections": sections,
    }
    return SLD.model_validate(sld)


def _groups(items: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    """Feeders/motors -> wizard groups: identical neighbours become one group with a quantity."""
    groups: list[dict[str, Any]] = []
    for it in items:
        g = {k: (list(it.get(k) or []) if k == "extras" else it.get(k)) for k in keys}
        if groups and {k: groups[-1][k] for k in keys} == g:
            groups[-1]["quantity"] += 1
        else:
            groups.append({**g, "quantity": 1})
    return groups


def sld_to_state(sld: SLD) -> dict[str, Any]:
    """The reverse of build_sld: an SLD (uploaded or generated) -> a finished wizard state at review,
    so every section can be edited, deleted or added to without AI."""
    d = sld.model_dump()
    bus = d["busbar_sections"]
    answers: dict[str, Any] = {
        "mode": "guided",
        "project_name": d["project"]["name"],
        "drawing_no": d["project"]["drawing_no"],
        "page_size": d["page"]["size"], "orientation": d["page"]["orientation"],
        "source": d["supply"]["source"], "voltage": d["supply"]["voltage"],
        "busbar_count": 2 if len(bus) > 1 else 1,
        # the wizard has one busbar rating for the panel: keep the largest
        "busbar_rating": max(b["rating_a"] for b in bus),
        "material": bus[0]["material"], "neutral": bus[0]["neutral"],
    }
    sections = []
    for i, s in enumerate(d["sections"], 1):
        sec: dict[str, Any] = {"id": f"S{i}", "type": s["type"], "name": s["name"], "params": {}, "groups": [],
                               "busbar_section": s["busbar_section"]}
        if s["type"] == "OUTGOING":
            sec["groups"] = _groups(s["feeders"], ("type", "rating_a", "trip_a", "poles", "extras", "load_name", "load_type"))
        elif s["type"] == "MOTOR_FEEDER":
            sec["groups"] = _groups(s["motors"], ("kw", "starter", "extras", "load_name"))
        else:
            sec["params"] = s["params"] or {}
        sections.append(sec)
    return {"answers": answers, "sections": sections, "draft": None, "done": True, "n": len(sections)}


def page_labels() -> list[str]:
    return [o["value"] for o in options()["page_sizes"]]
