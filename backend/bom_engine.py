"""SLD -> Bill of Materials using rules from config/bom_rules.yaml (no LLM)."""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

import registry
from schema import SLD, BusCouplerParams, IncomerParams, MeteringParams, Section, ct_primary, options, rules, templates

MAIN, ACC, METER, BUSBAR, ENCL = "Main Device", "Accessory", "Metering", "Busbar", "Enclosure"


@dataclass
class BomLine:
    section_id: str
    section_name: str
    category: str
    item: str
    spec: str
    qty: float
    unit: str
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tags"] = ", ".join(self.tags)
        return d


class _SectionBom:
    """Collects lines for one section and groups identical items."""

    def __init__(self, sid: str, name: str) -> None:
        self.sid, self.name = sid, name
        self.lines: dict[tuple[str, str, str, str], BomLine] = {}

    def add(self, category: str, item: str, spec: str, qty: float, unit: str = "No", tag: str | None = None) -> None:
        if qty <= 0:
            return
        key = (category, item, spec, unit)
        line = self.lines.get(key)
        if line is None:
            line = self.lines[key] = BomLine(self.sid, self.name, category, item, spec, 0, unit)
        line.qty += qty
        if tag and tag not in line.tags:
            line.tags.append(tag)

    def add_rule(self, category: str, rule: dict[str, Any], mult: float = 1, tag: str | None = None, **fmt: Any) -> None:
        self.add(category, rule["item"], rule["spec"].format(**fmt), rule.get("qty", 1) * mult, rule.get("unit", "No"), tag)


def _label(key: str, value: str) -> str:
    for o in options()[key]:
        if isinstance(o, dict) and o["value"] == value:
            return o["label"]
    return value


def _user_lines(sb: _SectionBom, cid: str, rating: int, tag: str) -> bool:
    """BOM lines of a component the user added (its bom_items). False if cid is not one."""
    c = registry.get().get(cid)
    if c is None or not c.user:
        return False
    for it in c.bom_items:
        sb.add(ACC, it.item, it.spec.replace("{rating_a}", str(rating)), it.qty, it.unit, tag)
    return True


def _pick_range(ranges: list[list[float]], value: float) -> list[float] | None:
    for lo, hi in ranges:
        if lo <= value <= hi:
            return [lo, hi]
    return None


def _pick_at_least(values: list[float], value: float) -> float | None:
    return next((v for v in values if v >= value), None)


def _fmt(x: float) -> str:
    return f"{x:g}"


def _breaker(sb: _SectionBom, btype: str, rating: int, poles: int, tag: str, label_key: str = "feeder_types",
             trip: int | None = None) -> None:
    rate = f"{rating}AF/{trip or rating}AT" if registry.rating_style(btype) == "af_at" else f"{rating}A"
    user = registry.get().get(btype)
    extra = f", {user.description}" if user is not None and user.user and user.description else ""
    sb.add(MAIN, _label(label_key, btype), f"{rate} {poles}P{extra}", 1, "No", tag)


# a BOM rule line -> the drawing symbol it counts (an Incoming that lists its parts one by one drops the rest)
PART_OF = {"Protection CT": "CT_P", "IDMTL overcurrent relay (O/C)": "OC", "IDMTL/DTL earth fault relay (E/F)": "EF",
           "Shunt trip (S/T)": "ST", "Time lag device (T/L)": "TL", "Ammeter": "AM", "Ammeter selector switch": "AS",
           "Voltmeter": "VM", "Voltmeter selector switch": "VS"}


def _part_of(rule: dict) -> str | None:
    item = str(rule.get("item", ""))
    if item == "Current transformer" and "ammeter" in str(rule.get("spec", "")):
        return "CT_A"
    return PART_OF.get(item)


def _comps(sb: _SectionBom, comps: list[str], tag: str, labels: dict[str, str] | None = None) -> None:
    """Components an Excel BOM lists that are drawn in their own symbol (Time switch, Contactor ...).
    "CT~7": an edited row drawn in that symbol; "BOX~7": one no symbol draws, counted by its own text."""
    for key in comps:
        cid = key.split("~")[0]
        if cid == "BOX":
            sb.add(ACC, (labels or {}).get(f"C:{key}") or "Item as written in the Excel", "", 1, "No", tag)
            continue
        c = registry.get().get(cid)
        if c is not None:
            sb.add(METER if c.category in ("meter", "relay") else ACC, c.name, "", 1, "No", tag)


def _meter_named(rule: dict, label: str) -> dict:
    """The DM line of a meter written in the rows as kWh / MFM / PQM: that meter's name."""
    if label == "DM" or "DM" not in str(rule.get("item", "")):
        return rule
    for cid, c in registry.get().components.items():
        if c.symbol and c.symbol.tokens and c.symbol.tokens[0] == label:
            return {**rule, "item": c.name}
    return {**rule, "item": f"Meter ({label})"}


def _extras(sb: _SectionBom, names: list[str], rating: int, tag: str, fuses: tuple[int, int] = (2, 2),
            has=lambda _k: True, meter: str = "DM", meter_parts: bool = False) -> None:
    """fuses: the DM supply fuse and the lamp fuse (A), as the BOM rows give them.
    has(part): is this symbol drawn (an Incoming that lists its parts one by one)."""
    for name in names:
        if _user_lines(sb, name, rating, tag):
            continue
        for rule in rules()["extras"][name]:
            if rule.get("needs") == "zct" and not registry.builtin_zct():
                continue
            if (part := _part_of(rule)) and not has(part):
                continue
            # an outgoing way of an Excel BOM: its metering CT and meter only when rows list them
            if meter_parts and name == "METERING" and \
                    (mp := {"Current transformer": "CT_M", "Digital meter (DM)": "DM"}.get(str(rule.get("item")))) and not has(mp):
                continue
            if name == "METERING":
                rule = _meter_named(rule, meter)
            if rule.get("item") == "Fuse" and not (fuses[1] if "lamp_fuse" in str(rule.get("spec")) else fuses[0]):
                continue    # an Excel BOM lists no fuse: none is drawn, none is counted
            sb.add_rule(METER if name in ("METERING", "PROTECTION") else ACC, rule, tag=tag, rating_a=rating,
                        meter_fuse_a=fuses[0], lamp_fuse_a=fuses[1])


def _lugs(sb: _SectionBom, rating: int, poles: int, tag: str) -> None:
    cfg = rules()["lugs"]
    if rating >= cfg["min_rating_a"]:
        sb.add(ACC, cfg["item"], cfg["spec"].format(rating_a=rating), poles, "No", tag)


# ---------------------------------------------------------------- sections

def _incomer(sb: _SectionBom, s: Section) -> None:
    r = rules()["incomer"]
    p: IncomerParams = s.params  # type: ignore[assignment]
    _user_lines(sb, p.breaker, p.rating_a, s.id)          # an Incoming breaker the user added
    for e in p.extras:                                    # components the user added on / beside the line
        _user_lines(sb, e, p.rating_a, s.id)
    _breaker(sb, p.breaker, p.rating_a, p.poles, s.id, "incomer_breakers", p.trip)
    if p.protection and p.breaker in ("ACB", "MCCB"):
        _extras(sb, ["PROTECTION"], p.rating_a, s.id, has=p.has)
    if p.breaker == "ACB":
        for acc in r["acb_accessories"]:
            sb.add_rule(ACC, acc, tag=s.id)
    if p.mfm:
        sb.add(METER, "Current transformer", f"{p.ct_ratio}, {r['ct_spec']}", r["ct_qty"], "No", s.id)
        sb.add_rule(METER, _meter_named(r["mfm"], p.dm_label), tag=s.id)
    _comps(sb, p.comps, s.id, p.labels)
    if p.av_meters:
        for m in r["analog_meters"]:
            if (part := _part_of(m)) and not p.has(part):
                continue
            full = p.ammeter_a if part == "AM" and p.ammeter_a else ct_primary(p.ct_ratio)
            sb.add_rule(METER, m, tag=s.id, ct_primary=full)
    for a in dict.fromkeys(p.extra_ammeters):   # ammeters the user added, each with its own range
        sb.add(METER, "Ammeter", f"0-{a}A", p.extra_ammeters.count(a), "No", s.id)
    if p.lamps:
        sb.add_rule(ACC, r["lamps"], tag=s.id)
    # the control fuses: one set for the meters and one for the lamps, or one set for both when they are the same
    meters = (p.mfm or p.av_meters) and p.meter_fuse_a > 0
    lamps_fuse = p.lamps and p.lamp_fuse_a > 0
    if meters and lamps_fuse and p.meter_fuse_a != p.lamp_fuse_a:
        sb.add_rule(ACC, r["control_mcb"], tag=s.id, fuse_a=p.meter_fuse_a, use="meter")
        sb.add_rule(ACC, r["control_mcb"], tag=s.id, fuse_a=p.lamp_fuse_a, use="lamp")
    elif meters or lamps_fuse:
        sb.add_rule(ACC, r["control_mcb"], tag=s.id, fuse_a=p.meter_fuse_a if meters else p.lamp_fuse_a,
                    use="meter / lamp" if meters and lamps_fuse else "meter" if meters else "lamp")
    if p.spd:
        sb.add_rule(ACC, r["spd"], tag=s.id, spd_class=p.spd_class)
        sb.add_rule(ACC, r["spd_backup_mcb"], tag=s.id)
    _lugs(sb, p.rating_a, p.poles, s.id)


def _metering(sb: _SectionBom, s: Section) -> None:
    r = rules()["metering"]
    p: MeteringParams = s.params  # type: ignore[assignment]
    cp = ct_primary(p.ct_ratio)
    if p.mfm:
        sb.add_rule(METER, r["mfm"], tag=s.id)
    if p.ammeter:
        for m in r["ammeter"]:
            sb.add_rule(METER, m, tag=s.id, ct_primary=cp)
    if p.voltmeter:
        for m in r["voltmeter"]:
            sb.add_rule(METER, m, tag=s.id)
    if p.mfm:
        sb.add(METER, "Current transformer", f"{p.ct_ratio}, {r['ct_spec']}", r["ct_qty"], "No", s.id)
    sb.add_rule(ACC, r["control_mcb"], tag=s.id)


def _outgoing(sb: _SectionBom, s: Section) -> None:
    r = rules()["outgoing"]
    modules = 0
    for f in s.feeders:
        _breaker(sb, f.type, f.rating_a, f.poles, f.id, trip=f.trip)
        _user_lines(sb, f.type, f.rating_a, f.id)
        _extras(sb, f.extras, f.rating_a, f.id, (f.meter_fuse_a, f.lamp_fuse_a), has=f.has, meter=f.meter_label, meter_parts=True)
        _comps(sb, f.comps, f.id, f.labels)
        # extra lines per breaker type: components.yaml `bom: [handle, din_rail, fuse_link]`
        if registry.bom_flag(f.type, "handle"):
            sb.add_rule(ACC, r["mccb_handle"], tag=f.id, rating_a=f.rating_a)
        if registry.bom_flag(f.type, "din_rail"):
            modules += f.poles * r["din_rail"]["modules_per_pole"]
        if registry.bom_flag(f.type, "fuse_link"):
            sb.add(ACC, r["fuse_link"]["item"], r["fuse_link"]["spec"].format(rating_a=f.rating_a), f.poles, "No", f.id)
        _lugs(sb, f.rating_a, f.poles, f.id)
        g = r["gland"]
        sb.add(ACC, g["item"], g["spec"], g["qty_per_feeder"], g["unit"], f.id)
    if modules:
        d = r["din_rail"]
        sb.add(ACC, d["item"], d["spec"], math.ceil(modules / d["modules_per_rail"]), "No")


def resolve_starter(kw: float, starter: str) -> str:
    """AUTO -> DOL or STAR_DELTA by kW threshold in yaml."""
    if starter != "AUTO":
        return starter
    return "DOL" if kw <= rules()["motor"]["auto_dol_max_kw"] else "STAR_DELTA"


def motor_flc(kw: float) -> float:
    return round(kw * rules()["motor"]["flc_per_kw"], 1)


def motor_protection(kw: float, starter: str) -> tuple[str, str]:
    """Main protective device for a motor: ('MPCB', '9-14A') or ('MCCB', '40A')."""
    m = rules()["motor"]
    flc = motor_flc(kw)
    if resolve_starter(kw, starter) == "DOL":
        rng = _pick_range(m["mpcb_ranges"], flc)
        if rng:
            return "MPCB", f"{_fmt(rng[0])}-{_fmt(rng[1])}A"
    rating = _pick_at_least(m["mccb_ratings"], flc * m["star_delta_mccb_factor"]) or m["mccb_ratings"][-1]
    return "MCCB", f"{int(rating)}A"


def motor_feeder_mccb(kw: float) -> int:
    """Panel MCCB feeding a motor control panel (CP): at least factor x FLC."""
    m = rules()["motor"]
    return int(_pick_at_least(m["mccb_ratings"], motor_flc(kw) * m["star_delta_mccb_factor"]) or m["mccb_ratings"][-1])


def _contactor(sb: _SectionBom, role: str, amps: float, tag: str) -> None:
    m = rules()["motor"]
    rating = _pick_at_least(m["contactor_ratings_ac3"], amps) or m["contactor_ratings_ac3"][-1]
    sb.add(MAIN, "Contactor", f"{role}{int(rating)}A AC-3, 3P", 1, "No", tag)


def _olr(sb: _SectionBom, amps: float, tag: str) -> None:
    m = rules()["motor"]
    rng = _pick_range(m["olr_ranges"], amps) or m["olr_ranges"][-1]
    sb.add(MAIN, "Overload relay", f"{_fmt(rng[0])}-{_fmt(rng[1])}A", 1, "No", tag)


def _motor_section(sb: _SectionBom, s: Section) -> None:
    m = rules()["motor"]
    for mo in s.motors:
        flc = motor_flc(mo.kw)
        starter = resolve_starter(mo.kw, mo.starter)
        # In the panel: the MCCB feeding the motor control panel (as drawn)
        a = motor_feeder_mccb(mo.kw)
        sb.add(MAIN, "MCCB", f"{a}AF/{a}AT 3P (feeds {mo.load_name} CP)", 1, "No", mo.id)
        _extras(sb, mo.extras, a, mo.id)
        # In the motor control panel (CP): the starter, not drawn on the SLD
        cp = f"{mo.id} CP"
        dev, spec = motor_protection(mo.kw, mo.starter)
        sb.add(MAIN, f"{dev} (in CP)", f"{spec[:-1]}AF/{spec[:-1]}AT TP" if dev == "MCCB" else spec, 1, "No", cp)
        if starter == "DOL":
            _contactor(sb, "", flc, cp)
            _olr(sb, flc, cp)
        else:
            _contactor(sb, "Main, ", flc * m["main_delta_factor"], cp)
            _contactor(sb, "Delta, ", flc * m["main_delta_factor"], cp)
            _contactor(sb, "Star, ", flc * m["star_factor"], cp)
            _olr(sb, flc * m["olr_star_delta_factor"], cp)
            sb.add_rule(ACC, m["timer"], tag=cp)
        for rule in (*m["push_buttons"], *m["lamps"], m["control_mcb"]):
            sb.add_rule(ACC, rule, tag=cp)
        g = rules()["outgoing"]["gland"]
        sb.add(ACC, g["item"], g["spec"], g["qty_per_feeder"], g["unit"], mo.id)


def _bus_coupler(sb: _SectionBom, s: Section) -> None:
    r = rules()["bus_coupler"]
    p: BusCouplerParams = s.params  # type: ignore[assignment]
    _breaker(sb, p.breaker, p.rating_a, p.poles, s.id, "bus_coupler_breakers", p.trip)
    sb.add_rule(ACC, r["interlock"], tag=s.id)
    sb.add_rule(ACC, r["lamps"], tag=s.id)
    _lugs(sb, p.rating_a, p.poles, s.id)


BUILDERS = {
    "INCOMER": _incomer,
    "METERING": _metering,
    "OUTGOING": _outgoing,
    "MOTOR_FEEDER": _motor_section,
    "BUS_COUPLER": _bus_coupler,
}


def _enclosure(sb: _SectionBom, s: Section) -> None:
    e = rules()["enclosure"]
    w = templates()[s.type]["width_mm"]
    sb.add(ENCL, "Enclosure frame", f"{e['material']}, {e['ip_rating']}, {w}W x {e['height_mm']}H x {e['depth_mm']}D mm", 1, "No", s.id)
    sb.add(ENCL, "Door with lock", f"{e['material']}, {w} mm wide", 1, "No", s.id)
    sb.add(ENCL, "Gland plate", f"{w} x {e['depth_mm']} mm", 1, "No", s.id)


# ---------------------------------------------------------------- busbar

def busbar_size(rating_a: int, material: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Smallest standard phase size for the rating, plus the HALF-neutral size."""
    b = rules()["busbar"]
    sizes = b["sizes"]

    def area(s: dict[str, Any]) -> float:
        return s["count"] * s["width"] * s["thickness"]

    need = rating_a / b["current_density"][material]
    phase = next((s for s in sizes if area(s) >= need), None)
    if phase is None:
        raise ValueError(f"No standard busbar size in the yaml covers {rating_a}A.")
    half = next(s for s in sizes if area(s) >= area(phase) * b["half_neutral_fraction"])
    return phase, half


def _busbar(sld: SLD) -> list[BomLine]:
    b = rules()["busbar"]
    out: list[BomLine] = []
    for bb in sld.busbar_sections:
        widths = [templates()[s.type]["width_mm"] for s in sld.sections if s.busbar_section == bb.id]
        length_m = sum(widths) / 1000
        if not length_m:
            continue
        phase, half = busbar_size(bb.rating_a, bb.material)
        neutral = phase if bb.neutral == "FULL" else half
        mat = _label("materials", bb.material)
        sb = _SectionBom(bb.id, f"Busbar {bb.id} ({bb.rating_a}A)")
        sb.add(BUSBAR, f"{mat} busbar, phase", f"{phase['label']} mm, {bb.rating_a}A", round(b["phase_runs"] * length_m, 2), "m", bb.id)
        sb.add(BUSBAR, f"{mat} busbar, neutral", f"{neutral['label']} mm ({bb.neutral.lower()})", round(length_m, 2), "m", bb.id)
        sb.add(BUSBAR, "Busbar support", "SMC/DMC, 4-pole", math.ceil(length_m / b["support_spacing_m"]), "Set", bb.id)
        out.extend(sb.lines.values())
    return out


# ---------------------------------------------------------------- public

def _other(sld: SLD) -> list[BomLine]:
    """Other section (iSLD): mainbar + busbar, busduct header, testing, enclosure — one group per panel."""
    from other import other_details
    det = other_details(sld)
    sec = next((s for s in sld.sections if s.type == "OTHER"), None)
    sb = _SectionBom(sec.id if sec else "OTHER", sec.name if sec else "Other")
    for ln in _busbar(sld):  # mainbar / busbar copper, supports
        sb.add(ln.category, ln.item, ln.spec, ln.qty, ln.unit, ln.tags[0] if ln.tags else None)
    for b in det["busbars"]:
        if b["outgoing_amp_rating"]:
            sb.add(BUSBAR, "Outgoing busbar (droppers)", f"{b['outgoing_busbar']} mm, up to {b['outgoing_amp_rating']}A",
                   1, "Set", b["name"].split()[-1])
    h = det["busduct_header"]
    if h["needed"] and h["quantity"]:
        desc = f", {h['description']}" if h["description"] else ""
        sb.add(ACC, "Busduct header", f"{h['cross_sectional_area_mmsq']} mm²{desc}", h["quantity"], "No")
    for key, qty in det["testing"].items():
        if qty:
            t = rules()["other"]["testing"][key]
            sb.add("Testing", t["item"], "Site / factory test", qty, t["unit"])
    e = det["enclosure"]
    kind = _label("enclosure_types", e["enclosure_type"])
    wp = _label("enclosure_wp", e["wp_normal"])
    sb.add(ENCL, f"Enclosure, {kind}",
           f"{e['total_height_mm']}H x {e['total_width_mm']}W x {e['total_depth_mm']}D mm, {wp}, "
           f"{e['note']}, {e['total_cubicles']} cubicles, {e['total_poles']} poles", 1, "No")
    sb.add(ENCL, "Door with lock", f"{wp}", e["total_columns"], "No")
    sb.add(ENCL, "Gland plate", f"{e['total_depth_mm']} mm deep", e["total_columns"], "No")
    return list(sb.lines.values())


def build_bom(sld: SLD) -> list[BomLine]:
    """Full BOM: Incoming and Outgoing sections (devices), then the Other section of the panel."""
    lines: list[BomLine] = []
    for s in sld.sections:
        if s.type == "OTHER":
            continue
        sb = _SectionBom(s.id, s.name)
        BUILDERS[s.type](sb, s)
        lines.extend(sb.lines.values())
    lines.extend(_other(sld))
    return lines


def bom_counts(sld: SLD, lines: list[BomLine]) -> dict[str, Any]:
    """Plain counts that the chat LLM may quote (it never computes them itself)."""
    by_item: Counter[str] = Counter()
    for ln in lines:
        if ln.category == MAIN:
            by_item[f"{ln.item} {ln.spec}"] += ln.qty
    return {
        "sections": len(sld.sections),
        "feeders": sum(len(s.feeders) for s in sld.sections),
        "motors": sum(len(s.motors) for s in sld.sections),
        "bom_lines": len(lines),
        "main_devices": dict(by_item),
        "by_category": dict(Counter(ln.category for ln in lines)),
        "busbars": [
            {"id": bb.id, "rating_a": bb.rating_a, "phase_size": busbar_size(bb.rating_a, bb.material)[0]["label"]}
            for bb in sld.busbar_sections
        ],
    }
