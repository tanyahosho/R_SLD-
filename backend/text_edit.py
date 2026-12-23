"""Change a generated SLD with a short prompt, without AI (rules only, free, offline).

    add 2 nos 63A TPN MCCB for AC with ELR      add a 15kW pump star-delta
    remove F3 / delete F3, F5 / remove F3-F6    remove all spare feeders
    change F2 to 200A / F2 = 250AF/200AT MCCB   make F4 spare / F3 load Lift 1
    add ELR to F1, F2 / remove ELR from F1      change all 100A MCCB to 125A
    incomer 2000A ACB / change incomer to 1600A busbar 3200A / aluminium busbar
    page A0 / portrait                          project name Sunrise Towers
"""
from __future__ import annotations

import re
from typing import Any

import registry
from schema import SLD
from text_sld import TextSldError, _extra_name, _feeder_extras, _std_busbar, classify

REF_RE = re.compile(r"\b([FM])\s*-?\s*(\d{1,3})(?:\s*(?:-|TO|–)\s*[FM]?\s*-?\s*(\d{1,3}))?\b")
# Extra names (ELR, METERING, PROTECTION, LAMPS) come from config/components.yaml feeder_extras.


# an accessory added on its own goes on the Incoming: the Incoming setting that draws it
# the drawing symbols an added part brings (an Incoming made from an Excel BOM draws only those listed)
INC_SYMS = {"ammeter": ["AM", "CT_A", "AS"], "voltmeter": ["VM", "VS"], "selector": ["AS", "VS"],
            "relay": ["CT_P", "OC", "EF", "ST", "TL"]}
INC_PART = {"ammeter": "av_meters", "voltmeter": "av_meters", "selector": "av_meters", "meter": "mfm", "spd": "spd",
            "lamp": "lamps", "relay": "protection", "zct": "elr", "elr": "elr"}
INC_NAME = {"ammeter": "ammeter / voltmeter", "voltmeter": "ammeter / voltmeter", "selector": "ammeter / voltmeter",
            "meter": "meter (DM)", "spd": "surge arrester", "lamp": "indication lamps", "relay": "protection relays",
            "zct": "ZCT + ELR", "elr": "ELR"}

def _refs(t: str) -> list[str]:
    out: list[str] = []
    for m in REF_RE.finditer(t):
        a = int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        out += [f"{m.group(1)}{i}" for i in range(min(a, b), max(a, b) + 1)]
    return out


def _devices(d: dict[str, Any]) -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """id -> (device, its section) for every feeder and motor."""
    out = {}
    for s in d["sections"]:
        for f in s.get("feeders") or []:
            out[f["id"]] = (f, s)
        for m in s.get("motors") or []:
            out[m["id"]] = (m, s)
    return out


def _next_id(d: dict[str, Any], prefix: str) -> int:
    ids = [int(k[1:]) for k in _devices(d) if k[0] == prefix and k[1:].isdigit()]
    return max(ids, default=0) + 1


def _extras_in(t: str) -> list[str]:
    return registry.get().feeder_extras_in(t)


def edit(sld: SLD, message: str) -> tuple[SLD, str]:
    """Apply one edit. Raises TextSldError when the message is not an edit the rules know."""
    t = " " + re.sub(r"\s+", " ", message.upper()) + " "
    d = sld.model_dump()
    devs = _devices(d)
    done: list[str] = []

    # ---- page / orientation / project
    pg = re.search(r"\b(A[0-4])\b", t)
    if pg and re.search(r"PAGE|SHEET|SIZE|PAPER|\bUSE\b|\bON\b|PRINT", t) and not REF_RE.search(t):
        d["page"]["size"] = pg.group(1)
        done.append(f"page set to {pg.group(1)}")
    if re.search(r"\bPORTRAIT\b", t):
        d["page"]["orientation"] = "portrait"
        done.append("portrait page")
    elif re.search(r"\bLANDSCAPE\b", t):
        d["page"]["orientation"] = "landscape"
        done.append("landscape page")
    nm = re.search(r"(?:PROJECT|PANEL|TITLE)\s*(?:NAME)?\s*(?:TO|=|:|IS|AS)?\s+[\"“']?(.+?)[\"”']?\s*$", message.strip(), re.I)
    if nm and re.search(r"\b(?:RENAME|NAME|TITLE)\b", t) and not REF_RE.search(t):
        d["project"]["name"] = nm.group(1).strip()[:60]
        done.append(f"project name “{d['project']['name']}”")

    # ---- busbar
    if re.search(r"BUS\s*-?\s*BAR", t) and not re.search(r"\bADD\b", t):
        amp = re.search(r"(\d{2,4})\s*A\b", t)
        for b in d["busbar_sections"]:
            if amp:
                b["rating_a"] = int(amp.group(1))
            if re.search(r"ALUMIN|\bAL\b", t):
                b["material"] = "AL"
            elif re.search(r"COPPER|\bCU\b", t):
                b["material"] = "CU"
            if "FULL NEUTRAL" in t:
                b["neutral"] = "FULL"
            elif "HALF NEUTRAL" in t:
                b["neutral"] = "HALF"
        done.append("busbar updated")

    # ---- Incoming: "add SDU to the incoming" / "remove SDU from incoming" (components the user added)
    incoming = re.search(r"\bINCOM\w*|\bMAIN\s+BREAKER|\bI\s*/\s*C\b", t)
    user_named = registry.get().user_extras_in(t)
    if incoming and user_named and re.search(r"\b(?:ADD|INSERT|INCLUDE|PUT|REMOVE|DELETE|DROP)\b", t):
        drop = bool(re.search(r"\b(?:REMOVE|DELETE|DROP)\b", t))
        for s in d["sections"]:
            if s["type"] == "INCOMER":
                cur = set(s["params"].get("extras") or [])
                cur = cur - set(user_named) if drop else cur | set(user_named)
                s["params"]["extras"] = [u for u in registry.get().user_extras if u in cur]
        done.append(f"{'removed' if drop else 'added'} {', '.join(user_named)} on the Incoming")
        incoming = None

    # ---- incomer
    if incoming and not re.search(r"\b(?:ADD|REMOVE|DELETE)\b", t):
        it = classify(re.sub(r"\b(?:CHANGE|SET|MAKE|UPDATE|THE|INCOM\w*|TO|AS|=)\b", " ", t))
        for s in d["sections"]:
            if s["type"] != "INCOMER":
                continue
            p = s["params"]
            if it.af:
                p["rating_a"], p["trip_a"] = it.af, min(it.at or it.af, it.af)
                p["ct_ratio"] = f"{it.af}/5A"
            if it.btype in ("ACB", "MCCB", "ISOLATOR", *registry.user_breakers()):
                p["breaker"] = it.btype
            if it.poles:
                p["poles"] = it.poles
            reg = registry.get()
            # mfm: a meter (DM / EMS / MFM / kWh ...) or the plain word "meter"; an ammeter alone is av_meters
            mfm = reg.has_kind(t, "meter") or bool(re.search(r"\bMETER(?:S|ING)?\b", t))
            named = {"mfm": mfm, "spd": reg.has_kind(t, "spd"),
                     "lamps": reg.has_feeder_extra(t, "LAMPS"), "protection": reg.has_feeder_extra(t, "PROTECTION"),
                     "av_meters": reg.has_kind(t, "ammeter") or reg.has_kind(t, "voltmeter")}
            for key, on in named.items():
                if on:
                    p[key] = not re.search(r"\bWITHOUT\b|\bNO\b|\bREMOVE\b", t)
        if it.af:
            for b in d["busbar_sections"]:
                if b["rating_a"] < it.af:
                    b["rating_a"] = _std_busbar(it.af)
        done.append("Incoming updated")

    refs = _refs(t)
    verb_add = re.search(r"^\s*(?:PLEASE\s+)?(?:ADD|INSERT|INCLUDE|PUT)\b", t)
    verb_remove = re.search(r"^\s*(?:PLEASE\s+)?(?:REMOVE|DELETE|DROP|TAKE\s+OUT)\b", t)

    # ---- extras on given feeders: "add ELR to F1, F2" / "remove ELR from F1"
    extras = _extras_in(t)
    if refs and extras and (verb_add or verb_remove):
        for r in refs:
            if r in devs:
                dev = devs[r][0]
                cur = set(dev.get("extras") or [])
                cur = cur - set(extras) if verb_remove else cur | set(extras)
                dev["extras"] = [x for x in ("ELR", "METERING", "PROTECTION", "LAMPS", *registry.get().user_extras)
                                 if x in cur]
        done.append(f"{'removed' if verb_remove else 'added'} {', '.join(_extra_name(x) for x in extras)} on {', '.join(refs)}")
        refs = []
        verb_add = verb_remove = None

    # ---- remove feeders / motors
    if verb_remove and (refs or "SPARE" in t):
        gone = set(refs)
        if "SPARE" in t and not refs:
            gone = {k for k, (dev, _) in devs.items() if str(dev.get("load_name", "")).upper() == "SPARE"}
        missing = [r for r in refs if r not in devs]
        for s in d["sections"]:
            if s.get("feeders"):
                s["feeders"] = [f for f in s["feeders"] if f["id"] not in gone]
            if s.get("motors"):
                s["motors"] = [m for m in s["motors"] if m["id"] not in gone]
        d["sections"] = [s for s in d["sections"]
                         if s["type"] not in ("OUTGOING", "MOTOR_FEEDER") or s.get("feeders") or s.get("motors")]
        done.append(f"removed {len(gone) - len(missing)} feeder(s)" + (f" ({', '.join(missing)} not found)" if missing else ""))

    # ---- add feeders / motors
    elif verb_add and not refs:
        body = re.sub(r"^\s*(?:PLEASE\s+)?(?:ADD|INSERT|INCLUDE|PUT)\s+(?:ONE\s+MORE|ANOTHER|MORE)?", " ", t)
        it = classify(body)
        from text_sld import add_question
        if (q := add_question(body, it)) is not None:
            raise TextSldError(q)
        if it.kind == "breaker":
            outs = [s for s in d["sections"] if s["type"] == "OUTGOING"]
            if not outs:
                outs = [{"id": f"S{len(d['sections']) + 1}", "type": "OUTGOING", "name": "Outgoing Feeders",
                         "busbar_section": d["busbar_sections"][-1]["id"], "feeders": []}]
                d["sections"].insert(len(d["sections"]) - 1, outs[0])
            target = outs[-1]
            n0 = _next_id(d, "F")
            ftype = "MCCB" if it.btype == "ACB" else it.btype
            poles = it.poles or (4 if ftype in ("MCCB", "ISOLATOR", "FUSE_SWITCH", "RCCB") else 1)
            for k in range(it.qty):
                target["feeders"].append({"id": f"F{n0 + k}", "type": ftype, "rating_a": it.af,
                                          "trip_a": min(it.at or it.af, it.af), "poles": poles,
                                          "load_name": it.load or ("Spare" if it.spare else "Load"), "load_type": "LOAD",
                                          "extras": _feeder_extras(it)})
            done.append(f"added {it.qty} × {it.af}A {ftype.replace('_', ' ')} ({', '.join(f'F{n0 + k}' for k in range(it.qty))})")
        elif it.kind == "motor":
            mots = [s for s in d["sections"] if s["type"] == "MOTOR_FEEDER"]
            if not mots:
                mots = [{"id": f"S{len(d['sections']) + 1}", "type": "MOTOR_FEEDER", "name": "Motor Feeders",
                         "busbar_section": d["busbar_sections"][-1]["id"], "motors": []}]
                d["sections"].insert(len(d["sections"]) - 1, mots[0])
            n0 = _next_id(d, "M")
            for k in range(it.qty):
                mots[-1]["motors"].append({"id": f"M{n0 + k}", "kw": it.kw, "starter": it.starter,
                                           "load_name": it.load or "Motor", "extras": []})
            done.append(f"added {it.qty} × {it.kw:g} kW motor feeder")
        elif it.kind in INC_PART:
            # an ammeter, meter, surge arrester ... on its own: it goes on the Incoming
            from text_sld import _ammeter_range
            rng = _ammeter_range(body) if it.kind == "ammeter" else None
            for s in d["sections"]:
                if s["type"] != "INCOMER":
                    continue
                prm = s["params"]
                if rng is not None and prm.get("av_meters"):
                    # the Incoming has its ammeter already: this one is drawn beside it with its own range
                    prm["extra_ammeters"] = (list(prm.get("extra_ammeters") or []) + [rng] * max(1, it.qty))[:6]
                else:
                    prm[INC_PART[it.kind]] = True
                    # a drawing from an Excel BOM lists its Incoming symbols one by one: add this one's too
                    if prm.get("parts") is not None:
                        prm["parts"] = list(dict.fromkeys([*prm["parts"], *INC_SYMS.get(it.kind, [])]))
            done.append(f"added {'ammeter 0-%dA' % rng if rng is not None else INC_NAME.get(it.kind, it.kind)} to the Incoming")
        elif not done:
            raise TextSldError("What do you want to add? For example: add ammeter, add 2 nos 63A TPN MCCB.")

    # ---- change given feeders
    elif refs:
        body = REF_RE.sub(" ", t)
        body = re.sub(r"\b(?:CHANGE|SET|MAKE|UPDATE|MODIFY|TO|AS|=|THE|FEEDERS?|INTO)\b", " ", body)
        it = classify(body)
        name = re.search(r"(?:LOAD|NAME|RENAME\s+\S+\s+TO|CALL\w*)\s*(?:NAME)?\s*[:=]?\s*(.+)$", message, re.I)
        changed = []
        for r in refs:
            if r not in devs:
                continue
            dev, _ = devs[r]
            if r.startswith("F"):
                if it.af:
                    dev["rating_a"], dev["trip_a"] = it.af, min(it.at or it.af, it.af)
                if it.btype and it.btype != "ACB":
                    dev["type"] = it.btype
                if it.poles:
                    dev["poles"] = it.poles
            elif it.kw:
                dev["kw"] = it.kw
            if r.startswith("M") and re.search(r"STAR|DOL", t):
                dev["starter"] = "STAR_DELTA" if "STAR" in t else "DOL"
            if "SPARE" in t:
                dev["load_name"] = "Spare"
            elif name:
                dev["load_name"] = re.sub(r"^\s*(?:TO|AS)\s+", "", name.group(1).strip(), flags=re.I)[:40]
            changed.append(r)
        if not changed:
            raise TextSldError(f"{', '.join(refs)} is not on this drawing. Feeders are named F1, F2 ... and motors M1, M2 ...")
        done.append(f"changed {', '.join(changed)}")

    # ---- change all of a rating: "change all 100A MCCB to 125A"
    elif re.search(r"\bALL\b", t) and re.search(r"\bTO\b", t):
        left, right = re.split(r"\bTO\b", t, maxsplit=1)
        a, b = classify(left), classify(right)
        if a.af and b.af:
            n = 0
            for dev, _ in devs.values():
                if dev.get("rating_a") == a.af and (not a.btype or dev.get("type") == a.btype):
                    dev["rating_a"], dev["trip_a"] = b.af, min(b.at or b.af, b.af)
                    n += 1
            done.append(f"changed {n} feeder(s) from {a.af}A to {b.af}A")

    if not done:
        raise TextSldError("I could not read that change. Try: add 2 nos 63A TPN MCCB, remove F3, "
                           "change F2 to 200A, add ELR to F1, busbar 3200A, or page A0. "
                           "Or use Edit components for any other change.")
    try:
        new = SLD.model_validate(d)
    except Exception as exc:
        raise TextSldError(f"That change makes the drawing invalid: {exc}") from exc
    return new, "Done: " + "; ".join(done) + "."
