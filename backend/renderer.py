"""SLD JSON -> JPG single line diagram, drawn in the reference consultant style.

Style (see config/symbol_legend.yaml and reference_sld/*.png):
  * busbar at the bottom of each row, outgoing feeders go UP from it,
    the incomer comes UP into the busbar from the source below;
  * MCB / MCCB = half-circle bump in the line, ACB = big X, isolator = switch blade,
    RCCB = bump with a short tail, CT = '3' coil beside the line;
  * labels like '250AF/ 200AT TPN MCCB', '20A SPN MCB', '63A TPN ISOL';
  * feeder extras: ZCT + ELR, CT + DM + EMS, IDMTL relays + S/T + T/L, lamps L1 L2 L3.
"""
from __future__ import annotations

import math
import re
import textwrap
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Arc, Circle, Polygon, Rectangle  # noqa: E402

import registry  # noqa: E402
from bom_engine import motor_feeder_mccb, resolve_starter  # noqa: E402
from schema import (  # noqa: E402
    SLD, BusCouplerParams, Feeder, IncomerParams, MeteringParams, Section, ct_primary, options, pole_label, rules,
)

# ---- geometry in drawing units ----
LABEL_UNITS = 0.36     # target text height in drawing units
MIN_FONT, MAX_FONT = 3.0, 9.0
SEC_PAD = 0.6          # padding inside a section box

TOP_PAD = 0.3          # space above the load labels of a row
TITLE_BAND = 0.9       # section name at the bottom-left of its box (as on the reference)
ROW_GAP = 2.4
BRK_H = 2.6            # breaker slot
FDR_END = 2.6          # outside the panel: end symbol + load label above the panel edge
FDR_TAIL = 0.6 + FDR_END   # cable from the last device to the panel edge, then FDR_END
PANEL_EDGE = (0, (8, 2, 1, 2))   # dash-dot board outline, as on the reference
SLOT = {"ELR": 1.7, "METERING": 1.9, "PROTECTION": 2.5, "LAMPS": 1.2}
FDR_ORDER = ["PROTECTION", "ELR", "METERING", "LAMPS"]   # bottom (near breaker) to top
USER_SLOT = 1.5        # a component the user added (on / beside the feeder line), above the built-in extras
USER_SYM = 0.8         # its symbol: longer side, in drawing units


def _slot(extra: str) -> float:
    return SLOT.get(extra, USER_SLOT)


def _extra_order() -> list[str]:
    return FDR_ORDER + registry.get().user_extras


def _user_extra(p: "_P", x: float, cy: float, c: object) -> None:
    """A component the user added, centred at height cy on the vertical line x (the line itself is
    drawn by the caller): in the line, or beside it on the left with a short tap."""
    key = c.symbol.key  # type: ignore[attr-defined]
    if c.placement == "on_line":  # type: ignore[attr-defined]
        w, _ = p.custom(x, cy, key)
        p.text(x + w / 2 + 0.2, cy, _user_label(c), size=0.75, ha="left", va="center")
    else:
        sx = x - 0.6 - USER_SYM / 2
        p.line(x, cy, sx, cy, lw=0.7)
        _, sh = p.custom(sx, cy, key)
        p.text(sx, cy + sh / 2 + 0.08, _user_label(c), size=0.7, ha="center", va="bottom")


def _slot_h(slot: str) -> float:
    return USER_SLOT if slot.startswith("U:") else _comp_h(slot[2:]) if slot.startswith("C:") else BELOW_H[slot]


def _comp_h(cid: str) -> float:
    """Height of a component slot: one COMP_SLOT per part a row names ("MCB+INDICATOR_LAMP~7": two)."""
    return COMP_SLOT * (cid.split("~")[0].count("+") + 1)


COMP_SLOT = 1.5        # a component an Excel BOM lists (Time switch, Contactor ...), drawn in its own symbol
COMP_D = 0.6           # its symbol's normal size, in drawing units


def text_w(s: str) -> float:
    """About how wide a component name (size 0.6) is, in drawing units."""
    return 0.17 * len(s)


def _chain(p: "_P", x: float, cy: float, cid: str, text: str = "") -> None:
    """Several parts one row names, drawn where ONE part was (an edited row: SLD.swaps): the first on the wire if
    it sits in a wire (MCB, contactor), the others side by side on one tap to the left, so they take no more
    height than the part they replace. The row's text once, right of the wire."""
    import pdf_symbols
    parts = cid.split("~")[0].split("+")
    reg = registry.get()
    first = reg.get(parts[0])
    if first is not None and first.symbol is not None and \
            pdf_symbols.INLINE.get(first.symbol.shape) == "v":
        with p.sym(f"C_{parts[0]}"):
            p.lib(x, cy, parts[0], on_line=True, label=False)
        parts = parts[1:]
    cur = x
    gap = 0.25
    for part in parts:
        with p.sym(f"C_{part}"):
            if part == "FUSE":
                p.line(cur, cy, cur - gap, cy, lw=0.7)
                p.fuse(cur - gap - 0.275, cy, label=_amps(text))
                cur -= gap + 0.55
            elif part == "LAMPSET":
                p.line(cur, cy, cur - gap - 0.55 - 0.3 - 1.4, cy, lw=0.7)
                p.fuse(cur - gap - 0.275, cy, label=_amps(text) or "2A")
                for i, n in enumerate(("L3", "L2", "L1")):
                    lx = cur - gap - 0.55 - 0.3 - 0.2 - i * 0.6
                    p.lamp(lx, cy)
                    p.text(lx, cy + 0.3, n, size=0.65, ha="center", va="bottom")
                cur -= gap + 0.55 + 0.3 + 1.6
            elif part == "BOX" or reg.get(part) is None or reg.get(part).symbol is None:  # type: ignore[union-attr]
                p.line(cur, cy, cur - gap, cy, lw=0.7)
                p.box(cur - gap - 0.35, cy, 0.7, 0.45)
                cur -= gap + 0.7
            else:
                sym = reg.get(part).symbol  # type: ignore[union-attr]
                w0, _ = pdf_symbols.size(sym.shape, {"token": sym.tokens[0] if sym.tokens else ""}, COMP_D, 0.24)
                p.line(cur, cy, cur - gap, cy, lw=0.7)
                p.lib(cur - gap - w0 / 2, cy, part, label=False)
                cur -= gap + w0
        cur -= 0.05


def _amps(text: str) -> str:
    """The rating a row writes ("fuse 4A" -> "4A"), or ""."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*A\b", text.upper())
    return f"{m.group(1)}A" if m else ""


def _comp(p: "_P", x: float, cy: float, cid: str, text: str = "") -> None:
    """A components.yaml component in its own symbol (the Edit PDF shape), centred at height cy on the line x
    (drawn by the caller): a device that sits in a wire (contactor, isolator ...) in the line, the rest
    beside it on the left with a short tap, its name above."""
    import pdf_symbols
    # "CT~7": a row edited in the app, drawn in the CT symbol (its row makes it its own). Like a real SLD it shows
    # the symbol's own name and the rating the row gives (fuse 2A, meter range), never the words the user typed
    edited = "~" in cid
    cid = cid.split("~")[0]
    if "+" in cid:                # a row that names several parts: each in its own symbol, one under the other
        parts = cid.split("+")
        top = cy + COMP_SLOT * (len(parts) - 1) / 2
        for i, part in enumerate(parts):
            _comp(p, x, top - COMP_SLOT * i, part + ("~" if edited else ""), text if i == 0 or edited else "")
        return
    if cid == "LAMPSET":          # fuse with indicating lamps: one set of L1 L2 L3 on a tap with its fuse
        amps = re.search(r"(\d+(?:\.\d+)?)\s*A\b", text.upper())
        with p.sym("C_LAMPSET"):
            p.line(x, cy, x - 2.75, cy, lw=0.7)
            p.fuse(x - 0.65, cy, label=f"{amps.group(1) if amps else 2}A")
            for i, n in enumerate(("L1", "L2", "L3")):
                lx = x - 2.75 + i * 0.6
                p.lamp(lx, cy)
                p.text(lx, cy + 0.3, n, size=0.65, ha="center", va="bottom")
        return   # no name written: the set says what it is (clicking its row marks it)
    if cid == "BOX":              # an edited row no symbol draws: a plain box with its text, beside the line
        with p.sym("C_BOX"):
            sx = x - 0.75 - 0.35
            p.line(x, cy, sx + 0.35, cy, lw=0.7)
            p.box(sx, cy, 0.7, 0.45)
            text = re.sub(r"(?:\s+-)+\s*$", "", text).strip()   # "xyz gadget -": a blank spec cell is not its name
            if text:   # nothing in the library draws it: its name is all that says what it is
                name = text if len(text) <= 26 else text[:25] + "…"
                p.text(min(sx + text_w(name) / 2, x - 0.12), cy + 0.3, name, size=0.6, ha="right", va="bottom")
        return
    if cid == "FUSE":             # an edited control fuse row (text_sld.CONTROL_FUSE_COMP): a fuse on a tap, its rating
        amps = re.search(r"(\d+(?:\.\d+)?)\s*A\b", text.upper())
        with p.sym("C_FUSE"):
            p.line(x, cy, x - 1.3, cy, lw=0.7)
            p.fuse(x - 0.75, cy)
            if amps:   # its rating, as a fuse is written on an SLD
                p.text(x - 0.75, cy + 0.14, f"{amps.group(1)}A", size=0.75, ha="center", va="bottom")
        return
    comp = registry.get().get(cid)
    if comp is None or comp.symbol is None:
        return
    inline = comp.symbol.shape in pdf_symbols.INLINE and pdf_symbols.INLINE[comp.symbol.shape] == "v"
    with p.sym(f"C_{cid}"):
        if inline:
            w, h = p.lib(x, cy, cid, on_line=True, label=edited or not text)
            if text and not edited:   # the name as the Excel row writes it, beside the symbol
                p.text(x + w / 2 + 0.2, cy, text if len(text) <= 26 else text[:25] + "…", size=0.6, ha="left", va="center")
        else:
            sym = comp.symbol
            token = sym.tokens[0] if sym.tokens else ""
            w0, _ = pdf_symbols.size(sym.shape, {"token": token}, COMP_D, 0.24)
            sx = x - 0.75 - w0 / 2
            p.line(x, cy, sx + w0 / 2, cy, lw=0.7)
            rng = _meter_range(comp, text) if sym.shape in ("circle", "meters") else ""
            if rng:
                # a meter: its range written on its left ("0-2500A"), like the drawing's other meters,
                # not the row's whole description
                p.lib(sx, cy, cid, label=False, rating=rng)
                return
            w, h = p.lib(sx, cy, cid, label=False)   # its name goes above it, clear of the tap line
            std = sym.label or (comp.name if len(comp.name) <= 14 else token or cid)
            name = std if edited else text or std
            if not (name == token and sym.shape in ("box", "circle")):   # a box already shows its letters (UV, PW)
                name = name if len(name) <= 26 else name[:25] + "…"
                # above the symbol, ending short of the line (a long name grows to the left)
                p.text(min(sx + text_w(name) / 2, x - 0.12), cy + h / 2 + 0.08, name, size=0.6, ha="right", va="bottom")


def _meter_range(comp: object, text: str) -> str:
    """The range a meter row writes ("MAXIMUM DEMAND AMMETER 0-2500A" -> "0-2500A"), by the symbol's
    rating patterns in components.yaml; "" if it gives none."""
    import re
    for rx in comp.symbol.rating or []:  # type: ignore[attr-defined]
        m = re.search(rf"(?<![\w.]){rx}(?![\w.])", text or "", re.I)
        if m:
            return m.group(0).replace(" ", "").upper()
    return ""


def _user_label(c: object) -> str:
    """Name written beside a user component: its rating and label ("63A SDU"), else its first word."""
    name = c.label or (c.symbol.label if c.symbol and c.symbol.label else "") or (c.words[0] if c.words else c.id)  # type: ignore[attr-defined]
    return f"{c.rating} {name}".strip()  # type: ignore[attr-defined]
FDR_R = 2.7            # label space right of a feeder line
FDR_L_PLAIN, FDR_L_EXTRA = 0.8, 3.4
INC_L, INC_R = 4.4, 5.2
BC_W = 5.0
BUS_LABEL_GAP = 2.0    # free band under the busbar for its label

# ---- page furniture in mm ----
BORDER_MM = 10
TITLE_W_MM, TITLE_H_MM = 120, 28
INK = "#111111"
BOX_COLOR = "#6b7280"


@dataclass
class Column:
    section: Section
    kind: str                      # INC, MET, FDR, MOT, BC, EMPTY
    payload: object = None
    left: float = 0.0              # width left of the device line
    right: float = 0.0             # width right of the device line
    x: float = 0.0                 # device line x

    @property
    def w(self) -> float:
        return self.left + self.right


@dataclass
class Row:
    sections: list[Section] = field(default_factory=list)


# ================================================================== sizing

def _feeder_h(f: object) -> float:
    """Feeder or motor, inside the panel: breaker + extras + cable to the panel edge."""
    return BRK_H + sum(_slot(e) for e in f.extras) + sum(_comp_h(c) for c in getattr(f, "comps", [])) \
        + FDR_TAIL - FDR_END  # type: ignore[attr-defined]


def _out_label(oid: str, name: str, end: str, spare: bool) -> str:
    """Load label written vertically along the cable, as on the reference ('RESERVE FOR SUMP PUMP CP')."""
    if spare:
        return f"{oid}  SPARE"
    return f"{oid}  TO {name}" if end == "TAG" else f"{oid}  {name}"


def _motor_name(m: object) -> str:
    starter = "DOL" if resolve_starter(m.kw, m.starter) == "DOL" else "S/D"  # type: ignore[attr-defined]
    return f"{m.kw:g} kW {m.load_name.upper()} CP ({starter})"  # type: ignore[attr-defined]


CHAR_UNITS = 0.24      # approx. drawing units per character of a 0.9-size label


END_SYM = 1.1         # end symbol (board / isolator / arrow) at the top of the outgoing cable


def _end_h(row: "Row") -> float:
    """Outside the panel: the vertical label along the cable, then the end symbol on top (reference)."""
    labels = [_out_label(f.id, f.load_name, f.load_type, f.load_name.strip().lower() == "spare")
              for s in row.sections for f in s.feeders]
    labels += [_out_label(m.id, _motor_name(m), "ISOL", False) for s in row.sections for m in s.motors]
    return max([0.5 + CHAR_UNITS * len(t) + 0.3 + END_SYM for t in labels], default=FDR_END)


def _below_slots(s: Section) -> list[str]:
    """Device slots hanging below the busbar for incomer / metering, top to bottom."""
    p = s.params
    out: list[str] = []
    if isinstance(p, IncomerParams) and _sub_board(p):
        # sub-board incomer (reference SB boards): surge arrester at the busbar, then CT + DM,
        # ZCT + ELR + S/T tripping the breaker, the breaker, and the lamps below it
        if p.spd:
            out.append("SPD_TOP")
        if p.mfm:
            out.append("DM_R")
        out += [f"C:{c}" for c in p.comps]      # components an Excel BOM lists, each in its own symbol
        if p.elr:
            out.append("ELR")
        if p.protection:
            out.append("PROT")
        if p.extra_ammeters:
            out.append("AMETER_X")
        out += [f"U:{e}" for e in p.extras]     # components the user added: just above the breaker
        out.append("BRK")
        if p.lamps:
            out.append("LAMPS_B")
    elif isinstance(p, IncomerParams):
        if p.voltmeter:
            out.append("VMETER")
        elif p.lamps:
            out.append("LAMPS")
        if p.ammeter:
            out.append("AMETER")
        if p.extra_ammeters:
            out.append("AMETER_X")
        if p.mfm:
            out.append("DM")
        out += [f"C:{c}" for c in p.comps]      # components an Excel BOM lists: above the trip wiring
        if p.elr:
            out.append("ELR")
        if p.protection and p.breaker in ("ACB", "MCCB"):
            out.append("PROT")
        out += [f"U:{e}" for e in p.extras]     # components the user added: just above the breaker
        out.append("BRK")
        if p.spd:
            out.append("SPD")
    elif isinstance(p, MeteringParams):
        if p.voltmeter:
            out.append("VMETER")
        if p.ammeter:
            out.append("AMETER")
        if p.mfm:
            out.append("DM")
    return out


BELOW_H = {"VMETER": 1.2, "LAMPS": 1.2, "AMETER": 1.9, "DM": 1.9, "PROT": 2.5, "BRK": BRK_H, "SPD": 1.4, "SOURCE": 2.6,
           "SPD_TOP": 1.1, "DM_R": 1.9, "ELR": 2.3, "LAMPS_B": 1.2, "AMETER_X": 1.6}


def _sub_board(p: IncomerParams) -> bool:
    """An MCCB / isolator incomer without ammeter / voltmeter: drawn like the reference sub boards
    (SB.L1.02 ...). ACB main switchboard incomers keep the main switchboard layout (incomer.png)."""
    return p.breaker != "ACB" and not p.av_meters


def _lamp_sets(prm: object) -> int:
    """Sets of indicating lamps an Incoming draws (1 when it has lamps and does not say how many)."""
    return max(1, getattr(prm, "lamp_sets", 1) or 1)


def _below_slot_h(k: str, prm: object, is_inc: bool) -> float:
    """Height of one slot of an Incoming / metering column: the lamps grow by one row per set of L1 L2 L3."""
    h = _slot_h(k)
    if k in ("LAMPS", "LAMPS_B"):
        return h * _lamp_sets(prm)
    if k == "VMETER" and is_inc and getattr(prm, "lamps", False):
        return h + 0.8
    return h


def _below_h(s: Section) -> float:
    is_inc = isinstance(s.params, IncomerParams)
    return BUS_LABEL_GAP + sum(_below_slot_h(k, s.params, is_inc) for k in _below_slots(s)) + 0.6


def _columns(s: Section) -> list[Column]:
    if s.type == "INCOMER":
        return [Column(s, "INC", s.params, INC_L, INC_R)]
    if s.type == "METERING":
        return [Column(s, "MET", s.params, INC_L, INC_R)]
    if s.type == "BUS_COUPLER":
        return [Column(s, "BC", s.params, BC_W / 2, BC_W / 2)]
    if s.type == "OUTGOING":
        return [Column(s, "FDR", f, FDR_L_EXTRA if f.extras or f.comps else FDR_L_PLAIN, FDR_R) for f in s.feeders] \
            or [Column(s, "EMPTY", None, 1.5, 1.5)]
    return [Column(s, "MOT", m, FDR_L_EXTRA if m.extras else FDR_L_PLAIN, FDR_R) for m in s.motors] \
        or [Column(s, "EMPTY", None, 1.5, 1.5)]


SRC_OUT = 3.4         # below the panel edge: incoming cable / busduct down to its source


@dataclass
class Group:
    """One busbar run of a row (reference layout): outgoing ways go UP from the busbar, the incomer /
    metering hang BELOW it, centred under the ways, all inside ONE panel box. A bus coupler is its own
    narrow group between the two busbar runs."""
    busbar: str
    top: list[Column] = field(default_factory=list)
    below: list[Column] = field(default_factory=list)
    coupler: Section | None = None

    @property
    def top_w(self) -> float:
        return sum(c.w for c in self.top)

    @property
    def below_w(self) -> float:
        return sum(c.w for c in self.below)

    @property
    def w(self) -> float:
        if self.coupler is not None:
            return BC_W
        return max(self.top_w, self.below_w, 3.0) + 2 * SEC_PAD


def _groups(row: Row) -> list[Group]:
    out: list[Group] = []
    for s in row.sections:
        if s.type == "BUS_COUPLER":
            out.append(Group(s.busbar_section, coupler=s))
            continue
        if not out or out[-1].coupler is not None or out[-1].busbar != s.busbar_section:
            out.append(Group(s.busbar_section))
        cols = _columns(s)
        (out[-1].below if s.type in ("INCOMER", "METERING") else out[-1].top).extend(cols)
    return out


def _row_w(row: Row) -> float:
    return sum(g.w for g in _groups(row))


def _top_h(row: Row) -> float:
    hs = [_feeder_h(d) for s in row.sections for d in [*s.feeders, *s.motors]]
    return max(hs, default=1.0) + _end_h(row)


def _inner_below(row: Row) -> float:
    """Busbar down to the bottom panel edge."""
    below = max([_below_h(s) for s in row.sections if s.type in ("INCOMER", "METERING")], default=BUS_LABEL_GAP + 0.6)
    return below + TITLE_BAND


def _bot_h(row: Row) -> float:
    has_inc = any(s.type == "INCOMER" for s in row.sections)
    return _inner_below(row) + (SRC_OUT if has_inc else 0.6)


# ================================================================== rows

def _ordered_sections(sld: SLD) -> list[Section]:
    """Sections grouped by busbar, bus coupler placed between the two busbars."""
    order = [b.id for b in sld.busbar_sections]
    couplers = [s for s in sld.sections if s.type == "BUS_COUPLER"]
    out: list[Section] = []
    for i, bb in enumerate(order):
        out += [s for s in sld.sections if s.busbar_section == bb and s.type not in ("BUS_COUPLER", "OTHER")]
        if i == 0:
            out += couplers
    return out


def _n_cols(s: Section) -> int:
    return max(1, len(s.feeders) + len(s.motors)) if s.type in ("OUTGOING", "MOTOR_FEEDER") else 2


def sld_cap(sld: SLD) -> int:
    """Device columns that fit one row of the page."""
    cap = rules()["validation"]["devices_per_page"][sld.page.size]
    return cap if sld.page.orientation == "landscape" else max(4, int(cap * 0.7))


def _extent(rows: list[Row]) -> tuple[float, float]:
    """Drawing width and height (drawing units) of these rows."""
    row_w = [_row_w(r) for r in rows]
    row_h = [TOP_PAD + _top_h(r) + _bot_h(r) for r in rows]
    return max(row_w) + 2, sum(row_h) + ROW_GAP * (len(rows) - 1) + 1.0


def _split_rows(sld: SLD, sections: list[Section], box: tuple[float, float] | None = None) -> list[Row]:
    """Rows of sections. At least as many rows as the page needs (devices_per_page); when the drawing
    area `box` (inches) is given, the row count that draws everything biggest is used, so a long board
    on an A1 / A0 sheet wraps into rows like a consultant drawing instead of one thin strip."""
    total = sum(_n_cols(s) for s in sections)
    least = max(1, math.ceil(total / sld_cap(sld)))
    if box is None or total < 8:
        return _split_rows_n(sections, least)
    best: tuple[float, list[Row]] | None = None
    for n in range(least, min(least + 5, max(least, total // 4)) + 1):
        rows = _split_rows_n(sections, n)
        w, h = _extent(rows)
        upi = max(w / box[0], h / box[1])  # drawing units per inch: smaller = bigger drawing
        if best is None or upi < best[0] * 0.97:
            best = (upi, rows)
    assert best is not None
    return best[1]


def _split_rows_n(sections: list[Section], n_rows: int) -> list[Row]:
    total = sum(_n_cols(s) for s in sections)
    n_rows = max(1, n_rows)
    target = math.ceil(total / n_rows)
    rows = [Row()]
    acc = 0
    for s in sections:
        rest: Section | None = s
        part = 0
        while rest is not None:
            room = target - acc
            n = _n_cols(rest)
            splittable = rest.type in ("OUTGOING", "MOTOR_FEEDER") and n > 1
            if n <= room or not rows[-1].sections:
                take = n if n <= room or not splittable else max(1, room)
            elif splittable and room >= 2:
                take = room
            else:
                rows.append(Row())
                acc = 0
                continue
            key = "feeders" if rest.feeders else "motors"
            devs = getattr(rest, key) if splittable else []
            name = s.name if part == 0 else f"{s.name} (contd.)"
            if splittable and take < n:
                rows[-1].sections.append(rest.model_copy(update={key: devs[:take], "name": name}))
                rest = rest.model_copy(update={key: devs[take:]})
                rows.append(Row())
                acc = 0
                part += 1
            else:
                rows[-1].sections.append(rest.model_copy(update={"name": name}) if part else rest)
                acc += take
                rest = None
    return rows


# ================================================================== labels

def breaker_label(btype: str, rating: int, trip: int, poles: int, pole_text: str = "") -> str:
    """'250AF/\\n200AT\\nTPN\\nMCCB' (rating_style af_at), '40A,4P\\nRCCB' (rcd), '20A\\nSPN\\nMCB' (amp).
    Style and name come from config/components.yaml; pole_text "4P" / "TPN" overrides how 4 poles are written."""
    pl = pole_label(poles, btype, pole_text.lower() or None)
    name = registry.drawing_label(btype)
    style = registry.rating_style(btype)
    if style == "af_at":
        return f"{rating}AF/\n{trip}AT\n{pl}\n{name}"
    if style == "rcd":
        return f"{rating}A,{pole_label(poles, style='4p')}\n{name}"
    return f"{rating}A\n{pl}\n{name}"


# ================================================================== painter

def _data_box(artists: list[object]) -> tuple[float, float, float, float] | None:
    """(x0, y0, x1, y1) in drawing units around lines, patches and text anchors (None: nothing there)."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.text import Annotation, Text
    pts: list[tuple[float, float]] = []
    for a in artists:
        if isinstance(a, Line2D):
            pts += [tuple(v) for v in a.get_xydata()]
        elif isinstance(a, Patch):
            pts += [tuple(v) for v in a.get_path().transformed(a.get_patch_transform()).vertices]
        elif isinstance(a, Annotation):
            pts += [tuple(a.xy), tuple(a.xyann)]
        elif isinstance(a, Text):
            pts.append(tuple(a.get_position()))
    if not pts:
        return None
    xs, ys = [float(p[0]) for p in pts], [float(p[1]) for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class _P:
    """Primitive symbols on one matplotlib axes. y grows upward."""

    def __init__(self, ax: plt.Axes, fs: float) -> None:
        self.ax, self.fs = ax, fs
        self.pt_per_unit = fs / LABEL_UNITS     # render() sets the page's own scale
        # what was drawn for each part of the panel (S1:BRK, F3, BUS...): the app highlights it on hover
        self.regions: dict[str, list[object]] = {}
        self._col: list[str] = []   # the column being drawn (F3, S1): one symbol in it is "F3.DM"
        # an edited Excel row the app could not read: its typed text goes beside its symbol (SLD.row_text)
        self.row_text: dict[str, str] = {}
        self._row_put: list[tuple[str, list[object], str]] = []
        # an edited Excel row that is now another part: drawn where the part it was is (SLD.swaps)
        self.swaps: dict[str, list[str]] = {}
        self.wire_x = 0.0           # x of the wire of the column being drawn (a swapped part hangs on it)
        # where a swapped part was, and what was drawn in its place: wires that went to it are taken away
        self._cuts: list[tuple[tuple[float, float, float, float], set[int]]] = []

    @contextmanager
    def mark(self, key: str):  # type: ignore[no-untyped-def]
        before = {id(a) for a in self.ax.get_children()}
        self._col.append(key.split(":")[0].split(".")[0])
        swap = self.swaps.pop(key, None)
        try:
            yield
            if swap:
                self._swap(before, swap)
        finally:
            self._col.pop()
        if self._cuts and ":" in key:   # the group around a swapped part is drawn: cut the wires that went to it
            self._cut_wires(before)
        new = [a for a in self.ax.get_children() if id(a) not in before]
        if new:
            self.regions.setdefault(key, []).extend(new)
            for want, txt in list(self.row_text.items()):
                if key in want.split("|"):
                    self._row_put.append((key, new, txt))
                    del self.row_text[want]

    def _cut_wires(self, before: set[int]) -> None:
        """Wires of this group that ran to a part now swapped for another (an ELR's wire to the ZCT that is now a
        fuse), and the wires joined to them, are taken away. The column's own wire stays."""
        from matplotlib.lines import Line2D
        from matplotlib.text import Annotation
        cuts, self._cuts = self._cuts, []
        keep = set().union(*(k for _, k in cuts))
        wires = [a for a in self.ax.get_children() if id(a) not in before and id(a) not in keep
                 and (isinstance(a, Annotation) or isinstance(a, Line2D) and len(a.get_xydata()) >= 2
                      and not all(abs(float(x) - self.wire_x) < 0.02 for x, _ in a.get_xydata()))]

        def ends(a: object) -> list[tuple[float, float]]:
            if isinstance(a, Annotation):   # a trip arrow: from the part it came from to the breaker
                return [(float(a.xyann[0]), float(a.xyann[1]))]
            xy = a.get_xydata()  # type: ignore[attr-defined]
            return [(float(xy[0][0]), float(xy[0][1])), (float(xy[-1][0]), float(xy[-1][1]))]

        near = lambda pt, q: abs(pt[0] - q[0]) < 0.03 and abs(pt[1] - q[1]) < 0.03  # noqa: E731
        loose: list[tuple[float, float]] = []
        gone: set[int] = set()
        for (x0, y0, x1, y1), _ in cuts:
            for a in wires:
                if any(x0 - 0.05 <= x <= x1 + 0.05 and y0 - 0.05 <= y <= y1 + 0.05 for x, y in ends(a)):
                    gone.add(id(a))
                    loose += ends(a)
        grew = True
        while grew:     # and whatever wire continues from a cut one (the ELR's drop to its box)
            grew = False
            for a in wires:
                if id(a) not in gone and any(near(e, q) for e in ends(a) for q in loose):
                    gone.add(id(a))
                    loose += ends(a)
                    grew = True
        for a in wires:
            if id(a) in gone:
                a.remove()

    def _swap(self, before: set[int], swap: list[str]) -> None:
        """The part just drawn is now another one (its row was edited): take it away and draw the new part at
        its height, on the column's wire, so the edit replaces it in place."""
        old = [a for a in self.ax.get_children() if id(a) not in before]
        box = _data_box(old)
        for a in old:
            a.remove()
        if box is None:
            return
        x0, y0, x1, y1 = box
        drawn = {id(a) for a in self.ax.get_children()}
        on_wire = x0 < self.wire_x - 0.02 and x1 > self.wire_x + 0.02
        if on_wire:   # it sat on the wire: keep the wire whole
            self.line(self.wire_x, y0, self.wire_x, y1)
        cy, text = (y0 + y1) / 2, swap[1] if len(swap) > 1 else ""
        if "+" in swap[0].split("~")[0]:   # several parts: side by side, in no more room than the one they replace
            _chain(self, self.wire_x, cy, swap[0], text)
        else:
            _comp(self, self.wire_x, cy, swap[0], text)
        new = [a for a in self.ax.get_children() if id(a) not in drawn]
        if not on_wire and not (x0 <= self.wire_x + 0.02 and x1 >= self.wire_x - 0.02):
            # it hung off a wire of its own (the arrester at the end of its fuse, the BMS box beside the DM):
            # the new part takes its place there, on that wire, which stays
            self._beside(new, (x0, y0, x1, y1))
            return
        self._cuts.append(((x0, y0, x1, y1), {id(a) for a in new}))

    def _beside(self, new: list[object], old: tuple[float, float, float, float]) -> None:
        """Move a part drawn on the column's wire to where an off-wire part was. A part in a wire of its own
        (a lamp fuse between the lamps and the line) is drawn in that wire, at its middle; one at the end of a
        wire (the arrester after its fuse) ends where that wire does; a box beside the DM starts where its wire
        comes in. The wires stay."""
        from matplotlib.lines import Line2D
        from matplotlib.transforms import Affine2D
        x0, y0, x1, y1 = old
        wx, cy = self.wire_x, (y0 + y1) / 2
        flat = lambda a: isinstance(a, Line2D) and len(a.get_xdata()) == 2 and \
            abs(float(a.get_ydata()[0]) - float(a.get_ydata()[1])) < 1e-6   # noqa: E731
        taps = [a for a in new if flat(a) and any(abs(float(v) - wx) < 0.02 for v in a.get_xdata())]
        mine = {id(a) for a in new}
        wires = [a for a in self.ax.get_children() if id(a) not in mine and flat(a)
                 and y0 - 0.05 <= float(a.get_ydata()[0]) <= y1 + 0.05]
        through = any(min(map(float, a.get_xdata())) < x0 + 0.03 and max(map(float, a.get_xdata())) > x1 - 0.03
                      for a in wires)
        if through or x0 > wx:   # it is in a wire, or its wire comes in from the left: no tap of its own
            for a in taps:
                a.remove()
                new.remove(a)
        box = _data_box(new)
        if box is None:
            return
        if through:
            dx, dy = (x0 + x1) / 2 - (box[0] + box[2]) / 2, 0.0
        elif x0 > wx:
            dx, dy = x0 - box[0], 0.0
        else:   # its tap runs on to where the wire it hung on ends
            ends = [min(map(float, a.get_xdata())) for a in wires if x1 - 0.05 <= min(map(float, a.get_xdata())) <= x1 + 0.6]
            dx, dy = (min(ends) if ends else x1) - box[2], 0.0
            if ends:
                y = float(next(a for a in wires if min(map(float, a.get_xdata())) == min(ends)).get_ydata()[0])
                dy = y - cy
        for a in new:
            a.set_transform(Affine2D().translate(dx, dy) + self.ax.transData)  # type: ignore[attr-defined]

    @contextmanager
    def sym(self, name: str):  # type: ignore[no-untyped-def]
        """One symbol of the column being drawn (DM, EMS, CT_M ...): hovering its Excel row marks only it."""
        if not self._col:
            yield
            return
        with self.mark(f"{self._col[-1]}.{name}"):
            yield

    # basics
    def line(self, x0: float, y0: float, x1: float, y1: float, lw: float = 0.9, **kw: object) -> None:
        self.ax.plot([x0, x1], [y0, y1], color=kw.pop("color", INK), lw=lw, solid_capstyle="butt", **kw)

    def text(self, x: float, y: float, s: str, size: float = 1.0, **kw: object) -> None:
        self.ax.text(x, y, s, fontsize=self.fs * size, color=kw.pop("color", INK), linespacing=1.05, **kw)

    def box(self, cx: float, cy: float, w: float, h: float, label: str = "", size: float = 0.8, lid: bool = False) -> None:
        self.ax.add_patch(Rectangle((cx - w / 2, cy - h / 2), w, h, fill=False, lw=0.8, ec=INK))
        if lid:  # meters (DM, EMS, kWh) have a lid line across the top
            self.line(cx - w / 2, cy + h / 2 - h * 0.25, cx + w / 2, cy + h / 2 - h * 0.25, lw=0.6)
        if label:
            self.text(cx, cy - (h * 0.1 if lid else 0), label, size=size, ha="center", va="center")

    def arrow(self, x0: float, y0: float, x1: float, y1: float, dashed: bool = False) -> None:
        self.ax.annotate("", xy=(x1, y1), xytext=(x0, y0),
                         arrowprops={"arrowstyle": "-|>", "lw": 0.8, "color": INK, "shrinkA": 0, "shrinkB": 0,
                                     "linestyle": (0, (3, 2)) if dashed else "-", "mutation_scale": 6})

    def fuse(self, cx: float, cy: float, horizontal: bool = True, label: str = "") -> None:
        w, h = (0.55, 0.16) if horizontal else (0.16, 0.55)
        self.ax.add_patch(Rectangle((cx - w / 2, cy - h / 2), w, h, fill=True, lw=0.7, ec=INK, fc="white", zorder=3))
        if label:
            self.text(cx, cy + 0.15, label, size=0.75, ha="center", va="bottom")

    # devices on a vertical line, symbol centred at (x, cy)
    def bump(self, x: float, cy: float, r: float = 0.32) -> None:
        """MCB / MCCB: half circle bulging right, the line is broken across it."""
        self.ax.add_patch(Arc((x, cy), 2 * r, 2 * r, theta1=-90, theta2=90, lw=0.9, color=INK))

    def custom(self, cx: float, cy: float, key: str, size: float = USER_SYM) -> tuple[float, float]:
        """A symbol the user added from a photo (config/symbols/<key>.json): filled outlines, holes
        white. Centred on (cx, cy), longer side = size. Returns its width and height."""
        sym = registry.get().custom_symbol(key)
        aspect = float(sym.get("aspect") or 1.0)
        w, h = (size, size / aspect) if aspect >= 1 else (size * aspect, size)
        # white backing so a line drawn under the symbol does not show through its holes
        self.ax.add_patch(Rectangle((cx - w / 2, cy - h / 2), w, h, fill=True, lw=0, fc="white", zorder=2.5))
        for pts, depth in zip(sym.get("paths") or [], sym.get("depth") or []):
            if len(pts) < 3:
                continue
            xy = [(cx + px * size, cy + py * size) for px, py in pts]
            self.ax.add_patch(Polygon(xy, closed=True, lw=0, fc=INK if depth % 2 == 0 else "white", zorder=3 + depth))
        return w, h

    def lib(self, cx: float, cy: float, cid: str, d: float = COMP_D, on_line: bool = False,
            label: bool = True, rating: str = "") -> tuple[float, float]:
        """A component in its Edit PDF symbol (pdf_symbols.py, the same shape Edit PDF adds), centred on
        (cx, cy). on_line: it sits in the vertical line (the line is broken round it). Returns its size."""
        import pdf_symbols
        import pymupdf
        info = registry.get().get(cid).symbol  # type: ignore[union-attr]
        sym = {"token": info.tokens[0] if info.tokens else "", "lid": info.lid, "letters": list(info.letters),
               "label": (info.label or "") if label else "", "rating": rating, "prefix": info.prefix or ""}
        if not label and info.shape not in ("box", "circle", "split", "meters"):
            sym["token"] = ""      # shapes that write their token beside them as a name (ATS): the caller names it
        if info.shape == "custom":
            sym.update({"key": info.key, "aspect": registry.get().custom_symbol(info.key).get("aspect", 1.0)})
        fs = 0.24
        w, h = pdf_symbols.size(info.shape, sym, d, fs)
        # 1 drawing unit in points (set by render once the page scale is known): pdf_symbols font sizes
        # (drawing units) become matplotlib sizes
        pt = self.pt_per_unit

        def text(rect, s, size, color, rot, fit=None, squeeze=1.0):  # type: ignore[no-untyped-def]
            width = pdf_symbols.text_width(s, size, squeeze)
            if fit and width > fit:
                size *= fit / width
            c = (rect.tl + rect.br) / 2
            return {"op": "text", "c": (c.x, c.y), "s": s, "size": size}

        right, down = pymupdf.Point(1, 0), pymupdf.Point(0, -1)   # matplotlib y grows upward
        if on_line:   # the wire stops at the symbol's body
            self.ax.add_patch(Rectangle((cx - 0.05, cy - h / 2), 0.1, h, fill=True, lw=0, fc="white", zorder=2.4))
        for o in pdf_symbols.draw(info.shape, pymupdf.Point(cx, cy), w, h, right, down, sym, fs, (0, 0, 0), 0.8, 0,
                                  0.85, text, (right, down)):
            fill = (INK if o.get("ink") else "white") if o.get("fill") else None
            if o["op"] == "poly":
                pts = o.get("rings", [o["pts"]])
                for ring in pts:
                    if fill is not None and o.get("closed"):
                        self.ax.add_patch(Polygon(ring, closed=True, lw=o["width"], ec=INK if o["width"] else "none",
                                                  fc=fill, zorder=3))
                    else:
                        xs, ys = zip(*ring + ([ring[0]] if o.get("closed") else []))
                        self.ax.plot(xs, ys, color=INK, lw=o["width"], zorder=3, solid_capstyle="butt")
            elif o["op"] == "circle":
                self.ax.add_patch(Circle(o["c"], o["r"], lw=o["width"], ec=INK, fc=fill or "none",
                                         fill=fill is not None, zorder=3))
            elif o["op"] == "text":
                self.ax.text(o["c"][0], o["c"][1], o["s"], fontsize=o["size"] * pt, color=INK, ha="center",
                             va="center", zorder=4)
        return w, h

    def acb(self, x: float, cy: float, r: float = 0.42) -> None:
        self.line(x - r, cy - r, x + r, cy + r)
        self.line(x - r, cy + r, x + r, cy - r)

    def isolator(self, x: float, cy: float) -> None:
        self.ax.add_patch(Circle((x, cy - 0.35), 0.07, fill=False, lw=0.8, ec=INK, zorder=3, fc="white"))
        self.line(x, cy - 0.35, x + 0.42, cy + 0.35)

    def rcd_tail(self, x: float, cy: float, r: float = 0.32) -> None:
        """RCCB: ')-|' tail on the right of the bump."""
        self.line(x + r, cy, x + r + 0.3, cy)
        self.line(x + r + 0.3, cy - 0.12, x + r + 0.3, cy + 0.12)

    def coil(self, x: float, cy: float, label: str = "", r: float = 0.13) -> None:
        """CT / ZCT: '3'-shaped coil just right of the line."""
        for dy in (r, -r):
            self.ax.add_patch(Arc((x, cy + dy), 2 * r, 2 * r, theta1=-90, theta2=90, lw=0.8, color=INK))
        if label:
            self.text(x + 0.35, cy, label, size=0.8, ha="left", va="center")

    def zct(self, x: float, cy: float) -> None:
        """Legend: zero phase CT = two '>' chevrons across the line: points to the right, open side left
        (the ELR lead meets the middle point on the left), as on the reference drawings."""
        pts = [(x - 0.12, cy + 0.34), (x + 0.14, cy + 0.17), (x - 0.12, cy), (x + 0.14, cy - 0.17), (x - 0.12, cy - 0.34)]
        self.ax.plot([p[0] for p in pts], [p[1] for p in pts], color=INK, lw=0.8)
        self.text(x + 0.45, cy, "ZCT", size=0.8, ha="left", va="center")

    def contactor(self, x: float, y0: float, y1: float) -> float:
        """Legend: contactor = 'M' zig-zag with N under it, drawn in the line. Returns centre y."""
        cy = (y0 + y1) / 2
        h = 0.55
        self.line(x, y0, x, cy - h / 2)
        pts = [(x, cy - h / 2), (x + 0.12, cy + h / 2), (x + 0.24, cy - h / 2 + 0.1), (x + 0.36, cy + h / 2),
               (x + 0.48, cy - h / 2 + 0.05)]
        self.ax.plot([p[0] for p in pts], [p[1] for p in pts], color=INK, lw=0.9)
        self.line(x, cy + h / 2, x, y1)
        self.text(x + 0.12, cy - h / 2 - 0.08, "N", size=0.6, ha="center", va="top")
        return cy

    def board(self, cx: float, cy: float, kind: str, w: float = 1.1, h: float = 0.5) -> None:
        """Legend: DB = box half filled black, SB = box with diagonal, MCC = dashed box with diagonal."""
        x0, y0 = cx - w / 2, cy - h / 2
        ls = (0, (3, 2)) if kind == "MCC" else "-"
        self.ax.add_patch(Rectangle((x0, y0), w, h, fill=True, fc="white", lw=0.9, ec=INK, ls=ls, zorder=3))
        if kind == "DB":
            from matplotlib.patches import Polygon
            self.ax.add_patch(Polygon([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h)], closed=True, fc=INK, ec=INK,
                                      lw=0.9, zorder=4))
        else:
            self.line(x0, y0, x0 + w, y0 + h, lw=0.9, ls=ls, zorder=4)

    def end_isolator(self, cx: float, cy: float, s: float = 0.42) -> None:
        """Legend (switches): isolator at the equipment = square with a flag on its top-right corner."""
        self.ax.add_patch(Rectangle((cx - s / 2, cy - s / 2), s, s, fill=True, fc="white", lw=0.9, ec=INK, zorder=3))
        fx = cx + s * 0.25
        self.line(fx, cy + s / 2, fx, cy + s / 2 + 0.14, lw=0.9)
        self.line(fx, cy + s / 2 + 0.14, fx + 0.22, cy + s / 2 + 0.14, lw=0.9)

    def tag_circle(self, cx: float, cy: float, tag: str, r: float = 0.33) -> None:
        self.ax.add_patch(Circle((cx, cy), r, fill=True, fc="white", lw=0.9, ec=INK, zorder=3))
        self.text(cx, cy, tag, size=0.8, ha="center", va="center", zorder=4)

    def gland(self, x: float, y: float, s: float = 0.2) -> None:
        """Legend: cable gland = filled triangle where the cable leaves the board."""
        from matplotlib.patches import Polygon
        self.ax.add_patch(Polygon([(x - s / 2, y - s * 0.4), (x + s / 2, y - s * 0.4), (x, y + s * 0.6)],
                                  closed=True, fc=INK, ec=INK, lw=0.6, zorder=4))

    def lamp(self, cx: float, cy: float, r: float = 0.2) -> None:
        self.ax.add_patch(Circle((cx, cy), r, fill=True, lw=0.8, ec=INK, fc="white", zorder=3))
        k = r * 1.35
        self.line(cx - k, cy - k, cx + k, cy + k, lw=0.7, zorder=4)
        self.line(cx - k, cy + k, cx + k, cy - k, lw=0.7, zorder=4)

    def meter(self, cx: float, cy: float, letter: str, r: float = 0.26) -> None:
        self.ax.add_patch(Circle((cx, cy), r, fill=True, lw=0.8, ec=INK, fc="white", zorder=3))
        self.text(cx, cy, letter, size=0.85, ha="center", va="center", zorder=4)

    def selector(self, cx: float, cy: float, r: float = 0.14) -> None:
        self.ax.add_patch(Circle((cx, cy), r, fill=True, lw=0.8, ec=INK, fc="white", zorder=3))
        self.line(cx - r, cy - r, cx + r, cy + r, lw=0.7, zorder=4)

    def split_box(self, cx: float, cy: float, a: str, b: str, s: float = 0.55) -> None:
        """Relay square split by a diagonal (O/C, E/F, U/V...)."""
        self.ax.add_patch(Rectangle((cx - s / 2, cy - s / 2), s, s, fill=True, lw=0.8, ec=INK, fc="white", zorder=3))
        self.line(cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2, lw=0.7, zorder=4)
        self.text(cx - s * 0.22, cy + s * 0.15, a, size=0.6, ha="center", va="center", zorder=4)
        self.text(cx + s * 0.22, cy - s * 0.17, b, size=0.6, ha="center", va="center", zorder=4)

    def earth(self, cx: float, cy: float) -> None:
        for i, w in enumerate((0.36, 0.24, 0.12)):
            self.line(cx - w / 2, cy - i * 0.11, cx + w / 2, cy - i * 0.11, lw=0.8)

    def transformer(self, x: float, top: float, label: str) -> None:
        r = 0.5
        self.ax.add_patch(Circle((x, top - r), r, fill=False, lw=1.0, ec=INK))
        self.ax.add_patch(Circle((x, top - 1.75 * r), r, fill=False, lw=1.0, ec=INK))
        self.text(x + 0.8, top - 1.4 * r, label, ha="left", va="center")

    def generator(self, x: float, top: float, label: str) -> None:
        r = 0.6
        self.ax.add_patch(Circle((x, top - r), r, fill=False, lw=1.0, ec=INK))
        self.text(x, top - r, "G", size=1.15, ha="center", va="center")
        self.text(x + 0.85, top - r, label, ha="left", va="center")

    def motor(self, x: float, bottom: float, kw: float, phases: str) -> float:
        r = 0.7
        cy = bottom + r
        self.ax.add_patch(Circle((x, cy), r, fill=False, lw=1.0, ec=INK))
        self.text(x, cy + 0.12, "M", size=1.1, ha="center", va="center", weight="bold")
        self.text(x, cy - 0.32, phases, size=0.7, ha="center", va="center")
        self.text(x + r + 0.2, cy, f"{kw:g} kW", ha="left", va="center")
        return cy + r


# ================================================================== reusable groups

def _breaker(p: _P, x: float, y0: float, btype: str, label: str, dashed: bool = False) -> float:
    """Breaker slot on a vertical line from y0 to y0 + BRK_H (upward). Returns symbol centre y."""
    cy = y0 + BRK_H / 2
    r = 0.32
    ls = {"ls": (0, (4, 3))} if dashed else {}
    shape = registry.shape(btype)   # config/components.yaml
    comp = registry.breaker(btype)
    if shape == "custom" and comp is not None and comp.symbol is not None:   # a breaker the user added
        w, h = p.custom(x, cy, comp.symbol.key, 0.9)
        p.line(x, y0, x, cy - h / 2, **ls)
        p.line(x, cy + h / 2, x, y0 + BRK_H, **ls)
        p.text(x + w / 2 + 0.25, cy, label, size=0.9, ha="left", va="center")
        return cy
    if shape == "acb":
        p.line(x, y0, x, y0 + BRK_H, **ls)
        p.acb(x, cy)
    elif shape in ("isolator", "fuse_switch"):
        p.line(x, y0, x, cy - 0.35, **ls)
        p.line(x, cy + 0.35, x, y0 + BRK_H, **ls)
        p.isolator(x, cy)
        if shape == "fuse_switch":
            p.fuse(x, cy - 0.75, horizontal=False)
    else:  # bump / rcd: MCB, MCCB, RCCB, RCBO, typed types
        p.line(x, y0, x, cy - r, **ls)
        p.line(x, cy + r, x, y0 + BRK_H, **ls)
        p.bump(x, cy, r)
        if shape == "rcd":
            p.rcd_tail(x, cy, r)
    tail = 0.45 if shape == "rcd" else 0.0
    p.text(x + 0.55 + tail, cy, label, size=0.9, ha="left", va="center")
    return cy


def _dm_group(p: _P, x: float, cy: float, ct_label: str, link: str = "EMS", fuse_a: int = 2, label: str = "DM") -> None:
    """CT coil + DM (with EMS / BMS) on the left + 2A fuse supply."""
    with p.sym("CT_M"):
        p.coil(x, cy, ct_label)
    p.line(x, cy, x - 0.95, cy, lw=0.7)
    with p.sym("DM"):
        p.box(x - 1.5, cy, 1.1, 0.62, label, size=0.75, lid=True)
    w = 0.8 if len(link) <= 3 else 1.35     # "EMS/BMS" needs a wider box
    with p.sym("EMS"):
        p.box(x - 2.05 - w / 2, cy - 0.04, w, 0.45, link, size=0.65, lid=True)
    p.line(x - 1.5, cy - 0.31, x - 1.5, cy - 0.75, lw=0.7)
    p.line(x - 1.5, cy - 0.75, x, cy - 0.75, lw=0.7)
    if fuse_a:   # 0: an Excel BOM lists no fuse, the supply is a plain wire
        with p.sym("MFU"):      # the DM's supply fuse: a control fuse row "for DM" marks it
            p.fuse(x - 0.7, cy - 0.75, label=f"{fuse_a}A")


def _dm_only(p: _P, x: float, cy: float, fuse_a: int, label: str) -> None:
    """A meter an Excel BOM lists without a metering CT: the meter beside the line, wired to it."""
    p.line(x, cy, x - 0.95, cy, lw=0.7)
    with p.sym("DM"):
        p.box(x - 1.5, cy, 1.1, 0.62, label, size=0.75, lid=True)
    if fuse_a:
        with p.sym("MFU"):
            p.fuse(x - 0.5, cy, label=f"{fuse_a}A")


def _dm_group_right(p: _P, x: float, cy: float, ct_label: str, link: str, fuse_a: int = 2, label: str = "DM") -> None:
    """Sub-board incomer metering (reference SB.L1.02): CT coil on the left of the line with its label
    left of it, DM to the right with its EMS / BMS box, 2A fuse supply under the DM."""
    r = 0.13
    with p.sym("CT_M"):
        for dy in (r, -r):
            p.ax.add_patch(Arc((x, cy + dy), 2 * r, 2 * r, theta1=90, theta2=270, lw=0.8, color=INK))
        p.text(x - 0.35, cy, ct_label, size=0.8, ha="right", va="center")
    p.line(x, cy, x + 0.95, cy, lw=0.7)
    with p.sym("DM"):
        p.box(x + 1.5, cy, 1.1, 0.62, label, size=0.75, lid=True)
    p.line(x + 2.05, cy, x + 2.35, cy, lw=0.7)
    w = 0.8 if len(link) <= 3 else 1.35
    with p.sym("EMS"):
        p.box(x + 2.35 + w / 2, cy, w, 0.45, link, size=0.65)
    p.line(x + 1.5, cy - 0.31, x + 1.5, cy - 0.75, lw=0.7)
    p.line(x + 1.5, cy - 0.75, x, cy - 0.75, lw=0.7)
    if fuse_a:
        with p.sym("MFU"):
            p.fuse(x + 0.7, cy - 0.75, label=f"{fuse_a}A")


def _spd_left(p: _P, x: float, sy: float, cls: int = 2) -> None:
    """Lightning surge arrester on the left of the line, next to the busbar (reference SB boards):
    back-up fuse, the arrester box, earth, and the name to its left."""
    p.line(x, sy, x - 0.95, sy, lw=0.7)
    with p.sym("SFU"):      # its back-up fuse and the arrester are each a row of the BOM
        p.fuse(x - 0.5, sy)
    bx = x - 1.25
    with p.sym("SPD"):
        p.ax.add_patch(Rectangle((bx - 0.16, sy - 0.13), 0.32, 0.26, fill=False, lw=0.7, ec=INK))
        p.line(bx - 0.16, sy - 0.13, bx + 0.16, sy + 0.13, lw=0.6)
        p.line(bx - 0.16, sy + 0.13, bx + 0.16, sy - 0.13, lw=0.6)
        p.line(bx - 0.16, sy, bx - 0.34, sy, lw=0.7)
        for i, hh in enumerate((0.36, 0.24, 0.12)):
            p.line(bx - 0.34 - i * 0.1, sy - hh / 2, bx - 0.34 - i * 0.1, sy + hh / 2, lw=0.8)
        p.text(bx - 0.75, sy, f"LIGHTNING SURGE\nARRESTOR (CL {cls})", size=0.7, ha="right", va="center")


def _incomer_elr(p: _P, x: float, zy: float, brk_y: float) -> None:
    """ZCT on the incomer line, ELR below-left of it, S/T under the ELR, dashed trip down to the breaker."""
    if registry.builtin_zct():
        with p.sym("ZCT"):
            p.zct(x, zy)
    ex = x - 1.3
    p.line(x - 0.12, zy, ex, zy, lw=0.7)
    p.line(ex, zy, ex, zy - 0.55, lw=0.7)
    with p.sym("ELR"):
        p.box(ex, zy - 0.77, 0.85, 0.44, "ELR", size=0.65)
    p.line(ex, zy - 0.99, ex, zy - 1.35, lw=0.7)
    with p.sym("ST"):
        p.box(ex, zy - 1.55, 0.62, 0.4, "S/T", size=0.6)
    p.line(ex, zy - 1.75, ex, brk_y, lw=0.7, ls=(0, (3, 2)))
    p.arrow(ex, brk_y, x - 0.04, brk_y, dashed=True)


def _relay_group(p: _P, x: float, cy: float, rating: int, brk_y: float, parts: list[str] | None = None,
                 ct: int | None = None, ct_text: str = "") -> None:
    """Protection CT + IDMTL O/C + IDMTL/DTL E/F + S/T + T/L, the trip device's arrow to the breaker at brk_y.
    parts: only these of CT_P OC EF ST TL are drawn (an Excel BOM lists them one by one); None: all of them."""
    def has(k: str) -> bool:
        return parts is None or k in parts
    if has("CT_P"):
        with p.sym("CT_P"):
            p.coil(x, cy, ct_text or f"4x{ct or rating}/\n5A CT\nCL 5P 10.\n15VA")
    oc, ef = x - 1.05, x - 2.15
    relays = [rx for rx, k in ((oc, "OC"), (ef, "EF")) if has(k)]
    if relays:
        p.line(x, cy, oc + 0.28, cy, lw=0.7)   # CT to O/C (a plain wire where O/C is not drawn)
        if has("EF"):
            p.line(oc - (0.28 if has("OC") else -0.28), cy, ef + 0.28, cy, lw=0.7)
    if has("OC"):
        with p.sym("OC"):
            p.split_box(oc, cy, "O", "C")
            p.text(oc, cy + 0.38, "IDMTL", size=0.6, ha="center", va="bottom")
    if has("EF"):
        with p.sym("EF"):
            p.split_box(ef, cy, "E", "F")
            p.text(ef, cy + 0.38, "DTL", size=0.6, ha="center", va="bottom")
    sy = cy - 1.0
    st, tl = has("ST"), has("TL")
    if st or tl:
        # each relay drops to the trip device below it (S/T under E/F, T/L under O/C), or to the wire
        # joining them when its own device is not drawn
        if has("OC"):
            p.line(oc, cy - 0.28, oc, sy + (0.2 if tl else 0), lw=0.7)
        if has("EF"):
            p.line(ef, cy - 0.28, ef, sy + (0.2 if st else 0), lw=0.7)
        if (st or has("EF")) and (tl or has("OC")) and not (st and tl):
            p.line(ef + (0.31 if st else 0), sy, oc - (0.31 if tl else 0), sy, lw=0.7)
    if st:
        with p.sym("ST"):
            p.box(ef, sy, 0.62, 0.4, "S/T", size=0.6)
    if tl:
        with p.sym("TL"):
            p.box(oc, sy, 0.62, 0.4, "T/L", size=0.6)
    if st and tl:
        p.line(ef + 0.31, sy, oc - 0.31, sy, lw=0.7)
    # the last device in the chain trips the breaker: T/L, else S/T, else the relays themselves
    if tl or st:
        tx, ty = (oc, sy - 0.2) if tl else (ef, sy - 0.2)
    elif relays:
        tx, ty = relays[-1], cy - 0.28
    else:
        return
    p.line(tx, ty, tx, brk_y - 0.12, lw=0.7)
    p.arrow(tx, brk_y - 0.12, x - 0.06, brk_y - 0.12)


def lamp_sym(base: str, n: int) -> str:
    """Symbol name of the n-th set of lamps (from 1): LAMP, LAMP_2, LAMP_3 ... (LFU, LFU_2 ... for their fuses)."""
    return base if n <= 1 else f"{base}_{n}"


def _lamp_stack(p: _P, x: float, top: float, h: float, prm: object) -> None:
    """The Incoming's sets of indicating lamps, one under the other in the slot from top down to top - h."""
    sets = _lamp_sets(prm)
    step = h / sets
    for n in range(1, sets + 1):
        _lamps(p, x, top - step * (n - 0.5), getattr(prm, "lamp_fuse_a", 2), n)


def _lamps(p: _P, x: float, cy: float, fuse_a: int = 2, n: int = 1) -> None:
    """A set of phase indicating lamps L1 L2 L3 on a tap with its 2A fuse. The lamps (LAMP) and the fuse
    (LFU) are marked apart: an Excel "indicating lights" row marks the lamps, a "2A fuse" row the fuse.
    n: which set this is on its column (the 2nd set is LAMP_2 / LFU_2, so each row marks its own sets)."""
    p.line(x, cy, x - 2.75, cy, lw=0.7)
    if fuse_a:
        with p.sym(lamp_sym("LFU", n)):
            p.fuse(x - 0.65, cy, label=f"{fuse_a}A")
    with p.sym(lamp_sym("LAMP", n)):
        for i, n in enumerate(("L1", "L2", "L3")):
            lx = x - 2.75 + i * 0.6
            p.lamp(lx, cy)
            p.text(lx, cy + 0.3, n, size=0.65, ha="center", va="bottom")


# ================================================================== columns

def _draw_out(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, *, oid: str, btype: str, label: str,
              rating: int, extras: list[str], end: str, name: str, spare: bool = False,
              fuses: tuple[int, int] = (2, 2), parts: list[str] | None = None, ct_ratio: str = "",
              comps: list[str] | None = None, meter_label: str = "DM", labels: dict[str, str] | None = None) -> None:
    """One outgoing way, bottom to top: breaker, extras, cable to the panel edge (gland), end symbol, label.

    end: LOAD (arrow), DB / SB / MCC (legend block), TAG (arrow + tag circle), ISOL (equipment isolator).
    """
    p.wire_x = x
    with p.mark(f"{oid}:BRK"):
        brk_y = _breaker(p, x, bus_y, btype, label, dashed=spare)
    y = bus_y + BRK_H
    for e in _extra_order():
        if e not in extras:
            continue
        with p.mark(f"{oid}:{e}"):
            y = _draw_extra(p, x, y, e, rating, brk_y, fuses, parts, ct_ratio, meter_label, labels or {})
    for cid in comps or []:   # components an Excel BOM lists, each in its own symbol
        h = _comp_h(cid)
        with p.mark(f"{oid}:C:{cid}"):
            p.line(x, y, x, y + h)
            _comp(p, x, y + h / 2, cid, (labels or {}).get(f"C:{cid}", ""))
            y += h

    _draw_end(p, x, y, gland_y, oid=oid, end=end, name=name, spare=spare)


def _draw_extra(p: _P, x: float, y: float, e: str, rating: int, brk_y: float, fuses: tuple[int, int] = (2, 2),
                parts: list[str] | None = None, ct_ratio: str = "", meter_label: str = "DM",
                labels: dict[str, str] | None = None) -> float:
    """One extra of an outgoing way (metering, protection, ELR, lamps, a user component); returns the new y.
    fuses: the DM supply fuse and the lamp fuse (A), as the BOM rows give them.
    parts / ct_ratio: only these protection symbols, and the protection CT's ratio, as the Excel rows list them."""
    h = _slot(e)
    user = registry.get().get(e) if e not in SLOT else None
    if user is not None and user.symbol is not None:
        p.line(x, y, x, y + h)
        _user_extra(p, x, y + h / 2, user)
        return y + h
    p.line(x, y, x, y + h)
    if e == "PROTECTION":
        _relay_group(p, x, y + h - 0.5, rating, brk_y, parts, ct_primary(ct_ratio) if ct_ratio else None,
                     (labels or {}).get("CT_P", ""))
    elif e == "ELR":
        zy = y + h - 0.45
        if registry.builtin_zct():
            with p.sym("ZCT"):
                p.zct(x, zy)
        ex, ey = x - 1.45, zy - 0.75
        p.line(x, zy, ex, zy, lw=0.7)
        p.line(ex, zy, ex, ey + 0.22, lw=0.7)
        with p.sym("ELR"):
            p.box(ex, ey, 0.85, 0.44, "ELR", size=0.65)
        # dashed trip arrow down to the breaker
        p.line(ex + 0.42, ey, x - 0.42, ey, lw=0.7, ls=(0, (3, 2)))
        p.line(x - 0.42, ey, x - 0.42, brk_y + 0.14, lw=0.7, ls=(0, (3, 2)))
        p.arrow(x - 0.42, brk_y + 0.14, x - 0.04, brk_y + 0.14, dashed=True)
    elif e == "METERING":
        ct_txt = (labels or {}).get("CT_M") or f"{rating}/5A\nCT CL0.5\n15VA"
        if parts is None or ("CT_M" in parts and "DM" in parts):
            _dm_group(p, x, y + h - 0.6, ct_txt, fuse_a=fuses[0], label=meter_label)
        elif "CT_M" in parts:          # an Excel BOM lists the metering CT, no meter: the CT alone
            with p.sym("CT_M"):
                p.coil(x, y + h - 0.6, ct_txt)
        elif "DM" in parts:            # a meter row, no CT row: the meter on the line, fed through its fuse
            _dm_only(p, x, y + h - 0.6, fuses[0], meter_label)
    elif e == "LAMPS":
        _lamps(p, x, y + h / 2, fuses[1])
    return y + h


def _draw_end(p: _P, x: float, y: float, gland_y: float, *, oid: str, end: str, name: str, spare: bool) -> None:
    # Reference: the cable leaves the panel at the top edge (gland), its text runs UP along the left of
    # the line, and the end symbol (board / isolator / tag / arrow) sits at the top of the line.
    vlabel = _out_label(oid, name, end, spare)
    sym_y = gland_y + 0.5 + CHAR_UNITS * len(vlabel) + 0.3 + END_SYM / 2

    def write() -> None:
        p.text(x - 0.12, gland_y + 0.5, vlabel, rotation=90, ha="right", va="bottom", size=0.9)

    if spare:
        # Reference: a spare way is a dashed line through the panel edge, no gland, no end symbol
        p.line(x, y, x, gland_y + 0.5 + CHAR_UNITS * len(vlabel), ls=(0, (4, 3)))
        write()
        return
    p.line(x, y, x, gland_y)
    p.gland(x, gland_y)
    if end in ("DB", "SB", "MCC"):
        p.line(x, gland_y, x, sym_y - 0.25)
        p.board(x, sym_y, end)
    elif end == "ISOL":
        p.line(x, gland_y, x, sym_y - 0.21)
        p.end_isolator(x, sym_y)
    elif end == "TAG":
        # line up, turn right with an arrow; tag circle under the arrow (as on the MTS sheet)
        p.line(x, gland_y, x, sym_y)
        p.arrow(x, sym_y, x + 0.75, sym_y)
        p.tag_circle(x + 0.75, sym_y - 0.45, oid)
    else:
        p.line(x, gland_y, x, sym_y - 0.05)
        p.arrow(x, sym_y - 0.1, x, sym_y + 0.3)
    write()


def _draw_feeder(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, f: Feeder) -> None:
    with p.mark(f.id):
        _draw_feeder_in(p, x, bus_y, gland_y, top_y, f)


def _draw_feeder_in(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, f: Feeder) -> None:
    _draw_out(p, x, bus_y, gland_y, top_y, oid=f.id, btype=f.type, label=breaker_label(f.type, f.rating_a, f.trip, f.poles),
              rating=f.rating_a, extras=f.extras, end=f.load_type, name=f.load_name,
              spare=f.load_name.strip().lower() == "spare", fuses=(f.meter_fuse_a, f.lamp_fuse_a),
              parts=f.parts, ct_ratio=f.ct_ratio, comps=f.comps, meter_label=f.meter_label, labels=f.labels)


def _draw_motor(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, m: object, sld: SLD) -> None:
    """Reference style: the panel only has the MCCB feeding the motor control panel (CP);
    the starter is inside the CP, so the SLD shows MCCB -> cable -> isolator at the CP."""
    poles = 2 if sld.supply.voltage == "230V_1PH" else 3
    a = motor_feeder_mccb(m.kw)  # type: ignore[attr-defined]
    name = _motor_name(m)
    with p.mark(m.id):  # type: ignore[attr-defined]
        _draw_out(p, x, bus_y, gland_y, top_y, oid=m.id, btype="MCCB", label=breaker_label("MCCB", a, a, poles),  # type: ignore[attr-defined]
                  rating=a, extras=m.extras, end="ISOL", name=name)  # type: ignore[attr-defined]


def _draw_below(p: _P, x: float, bus_y: float, s: Section, sld: SLD, box_bottom: float) -> None:
    """Incomer / metering devices hanging below the busbar (incomer power flows up)."""
    p.wire_x = x
    prm = s.params
    is_inc = isinstance(prm, IncomerParams)
    ct = ct_primary(prm.ct_ratio) if prm.ct_ratio else 0  # type: ignore[union-attr]
    y = bus_y - BUS_LABEL_GAP
    slots = _below_slots(s)
    p.line(x, bus_y, x, y)
    brk_y = 0.0
    # Pre-compute the breaker centre so the relay group can point at it
    yy = y
    for k in slots:
        h = _below_slot_h(k, prm, is_inc)
        if k == "BRK":
            brk_y = yy - h / 2
        yy -= h
    for k in slots:
        h = _below_slot_h(k, prm, is_inc)
        with p.mark(f"{s.id}:{k}"):
            _below_slot(p, k, x, y, h, s, prm, is_inc, ct, brk_y)
        y = y - h
    if is_inc:
        _draw_source(p, x, y, box_bottom, sld)


def _below_slot(p: _P, k: str, x: float, y: float, h: float, s: Section, prm: object, is_inc: bool, ct: int,
                brk_y: float) -> None:
    """One device slot of an incomer / metering column, from y down to y - h."""
    bottom = y - h
    if k != "BRK":
        p.line(x, y, x, bottom)
    if k.startswith("U:"):
        user = registry.get().get(k[2:])
        if user is not None and user.symbol is not None:
            _user_extra(p, x, y - h / 2, user)
    elif k.startswith("C:"):
        _comp(p, x, y - h / 2, k[2:], getattr(prm, "labels", {}).get(k, ""))
    elif k == "VMETER":
        vy = y - 0.5
        lamps = is_inc and prm.lamps  # type: ignore[union-attr]
        p.line(x, vy, x - 2.25, vy, lw=0.7)
        # the fuse feeds the voltmeter and the lamps: with lamps it is the lamp fuse, else a meter fuse
        if fa := getattr(prm, "lamp_fuse_a" if lamps else "meter_fuse_a", 2):
            with p.sym("LFU" if lamps else "MFU"):
                p.fuse(x - 0.65, vy, label=f"{fa}A")
        has = getattr(prm, "has", lambda _k: True)
        if has("VS"):
            with p.sym("VS"):
                p.selector(x - 1.45, vy)
                p.text(x - 1.45, vy - 0.22, "VS", size=0.65, ha="center", va="top")
        if has("VM"):
            with p.sym("VM"):
                p.meter(x - 2.25, vy, "V")
                p.text(x - 2.6, vy, getattr(prm, "labels", {}).get("VM") or "0-500V", size=0.75, ha="right", va="center")
        if lamps:
            ly = vy - 0.85
            p.line(x - 1.05, vy, x - 1.05, ly, lw=0.7)
            p.line(x - 1.05, ly, x - 1.6, ly, lw=0.7)
            with p.sym("LAMP"):
                for i, n in enumerate(("L1", "L2", "L3")):
                    lx = x - 3.2 + i * 0.6
                    p.lamp(lx, ly)
                    p.text(lx, ly - 0.28, n, size=0.65, ha="center", va="top")
            p.line(x - 3.2, ly, x - 1.6, ly, lw=0.7)
    elif k == "LAMPS":
        _lamp_stack(p, x, y, h, prm)
    elif k == "AMETER":
        ay = y - 0.7
        has = getattr(prm, "has", lambda _k: True)
        if has("CT_A"):
            with p.sym("CT_A"):
                p.coil(x, ay, getattr(prm, "labels", {}).get("CT_A") or f"3x{ct}/5A CT\nCL1.0 15VA")
        p.line(x, ay, x - 2.25, ay, lw=0.7)
        if has("AS"):
            with p.sym("AS"):
                p.selector(x - 1.2, ay)
                p.text(x - 1.2, ay + 0.2, "AS", size=0.65, ha="center", va="bottom")
        if has("AM"):
            with p.sym("AM"):
                p.meter(x - 2.25, ay, "A")
                p.text(x - 2.6, ay, f"0-{getattr(prm, 'ammeter_a', None) or ct}A", size=0.75, ha="right", va="center")
        p.line(x - 2.25, ay - 0.26, x - 2.25, ay - 0.8, lw=0.7)
        p.line(x - 2.25, ay - 0.8, x, ay - 0.8, lw=0.7)
        if fa := getattr(prm, "meter_fuse_a", 2):
            with p.sym("MFU"):
                p.fuse(x - 1.2, ay - 0.8, label=f"{fa}A")
    elif k == "AMETER_X":
        # ammeters the user added (each with its own full scale), side by side on one tap with a 2A fuse
        ay = y - 0.55
        amps = prm.extra_ammeters[:6]  # type: ignore[union-attr]
        left = x - 1.6 - 0.95 * (len(amps) - 1)
        p.line(x, ay, left, ay, lw=0.7)
        if fa := getattr(prm, "meter_fuse_a", 2):
            p.fuse(x - 0.75, ay, label=f"{fa}A")
        for i, a in enumerate(amps):
            mx = x - 1.6 - 0.95 * i
            p.meter(mx, ay, "A")
            p.text(mx, ay - 0.34, f"0-{a}A", size=0.65, ha="center", va="top")
    elif k == "DM":
        _dm_group(p, x, y - 0.65, getattr(prm, "labels", {}).get("CT_M") or f"{prm.ct_ratio}\nCT CL0.5\n15VA",  # type: ignore[union-attr]
                  getattr(prm, "dm_link", "EMS"), getattr(prm, "meter_fuse_a", 2), getattr(prm, "dm_label", "DM"))
    elif k == "DM_R":
        n_ct = 4 if getattr(prm, "poles", 4) == 4 else 3
        _dm_group_right(p, x, y - 0.75, getattr(prm, "labels", {}).get("CT_M") or f"{n_ct}X{prm.ct_ratio} CT\nCL0.5 15VA",  # type: ignore[union-attr]
                        prm.dm_link,  # type: ignore[union-attr]
                        prm.meter_fuse_a, getattr(prm, "dm_label", "DM"))  # type: ignore[union-attr]
    elif k == "SPD_TOP":
        _spd_left(p, x, y - 0.5, getattr(prm, "spd_class", 2))
    elif k == "ELR":
        _incomer_elr(p, x, y - 0.45, brk_y)
    elif k == "LAMPS_B":
        _lamp_stack(p, x, y, h, prm)
    elif k == "PROT":
        _relay_group(p, x, y - 0.75, prm.rating_a, brk_y, prm.parts,  # type: ignore[union-attr]
                     ct_text=getattr(prm, "labels", {}).get("CT_P", ""))
    elif k == "BRK":
        b: IncomerParams = prm  # type: ignore[assignment]
        _breaker(p, x, bottom, b.breaker, breaker_label(b.breaker, b.rating_a, b.trip, b.poles, b.pole_text))
    elif k == "SPD":
        sy = y - 0.55
        p.line(x, sy, x + 0.35, sy, lw=0.7)
        p.ax.add_patch(Circle((x + 0.4, sy), 0.05, fill=False, lw=0.7, ec=INK))
        p.line(x + 0.45, sy, x + 0.8, sy + 0.18, lw=0.7)
        p.line(x + 0.85, sy, x + 0.95, sy, lw=0.7)
        p.ax.add_patch(Rectangle((x + 0.95, sy - 0.13), 0.32, 0.26, fill=False, lw=0.7, ec=INK))
        p.line(x + 0.95, sy - 0.13, x + 1.27, sy + 0.13, lw=0.6)
        p.line(x + 0.95, sy + 0.13, x + 1.27, sy - 0.13, lw=0.6)
        p.line(x + 1.27, sy, x + 1.45, sy, lw=0.7)
        for i, hh in enumerate((0.36, 0.24, 0.12)):
            p.line(x + 1.45 + i * 0.1, sy - hh / 2, x + 1.45 + i * 0.1, sy + hh / 2, lw=0.8)
        p.text(x + 0.4, sy - 0.3, f"LIGHTNING SURGE\nARRESTOR (CL {getattr(prm, 'spd_class', 2)})", size=0.7, ha="left", va="top")


def _down_gland(p: _P, x: float, y: float, s: float = 0.2) -> None:
    """Filled triangle pointing down where the incoming cable / busduct enters at the bottom panel edge."""
    from matplotlib.patches import Polygon
    p.ax.add_patch(Polygon([(x - s / 2, y + s * 0.4), (x + s / 2, y + s * 0.4), (x, y - s * 0.6)],
                           closed=True, fc=INK, ec=INK, lw=0.6, zorder=4))


def _draw_source(p: _P, x: float, y: float, box_bottom: float, sld: SLD) -> None:
    """Reference: the incomer leaves the panel through the bottom edge and runs down to its source,
    with the supply text beside the line ('FROM MSB 3', busduct / cable note with a tick)."""
    volt = next(o["label"] for o in options()["voltages"] if o["value"] == sld.supply.voltage)
    src = sld.supply.source
    p.line(x, y, x, box_bottom)
    _down_gland(p, x, box_bottom)
    top = box_bottom - 0.9
    p.line(x, box_bottom, x, top)
    if src == "TRANSFORMER":
        p.transformer(x, top, f"FROM TRANSFORMER\n{volt}")
    elif src == "GENERATOR":
        p.generator(x, top, f"FROM DG SET\n{volt}")
    else:
        name = "LT SUPPLY" if src == "LT_SUPPLY" else src.replace("_", " ")
        p.line(x, top, x, top - 1.2)
        p.text(x + 0.3, top - 1.2, f"FROM {name}\n{volt}", ha="left", va="top")
    # Other section: busduct header, a note with a tick on the incoming line (as on the reference)
    from other import other_params
    o = other_params(sld)
    if o.header and o.header_qty:
        with p.mark("HEADER"):
            ty = box_bottom - 0.45
            p.line(x - 0.18, ty + 0.18, x + 0.18, ty - 0.18, lw=0.8)
            p.line(x, ty, x + 1.2, ty, lw=0.7)
            p.text(x + 1.3, ty, f"BUSDUCT HEADER {o.header_qty} x {o.header_csa} mm²", size=0.8, ha="left", va="center")


def _draw_coupler(p: _P, x0: float, x1: float, bus_y: float, prm: BusCouplerParams) -> None:
    """Bus coupler ACB / MCCB in the busbar run between BS1 and BS2."""
    mid = (x0 + x1) / 2
    if registry.shape(prm.breaker) == "acb":
        p.line(x0, bus_y, x1, bus_y, lw=1.2)
        p.acb(mid, bus_y, 0.4)
    else:
        r = 0.32
        p.line(x0, bus_y, mid - r, bus_y, lw=1.2)
        p.line(mid + r, bus_y, x1, bus_y, lw=1.2)
        p.ax.add_patch(Arc((mid, bus_y), 2 * r, 2 * r, theta1=0, theta2=180, lw=0.9, color=INK))
    lbl = breaker_label(prm.breaker, prm.rating_a, prm.trip, prm.poles).replace("\n", " ")
    p.text(mid, bus_y - 0.6, "BUS COUPLER\n" + lbl, size=0.85, ha="center", va="top")


# ================================================================== page

def _page_inches(sld: SLD) -> tuple[float, float]:
    w, h = options()["page_dimensions_in"][sld.page.size]
    return (h, w) if sld.page.orientation == "landscape" else (w, h)


def _title_block(fig: plt.Figure, sld: SLD, pw: float, ph: float) -> None:
    mm = 1 / 25.4
    w, h = TITLE_W_MM * mm / pw, TITLE_H_MM * mm / ph
    x0, y0 = 1 - BORDER_MM * mm / pw - w, BORDER_MM * mm / ph
    ax = fig.add_axes((x0, y0, w, h))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_linewidth(1.0)
    fs = 6.5
    ax.text(0.03, 0.78, sld.project.name, fontsize=fs + 2.5, weight="bold", va="center")
    ax.axhline(0.55, color=INK, lw=0.6)
    ax.axvline(0.5, ymax=0.55, color=INK, lw=0.6)
    ax.axhline(0.28, color=INK, lw=0.6)
    cells = [
        (0.03, 0.42, "Drawing no", sld.project.drawing_no or "—"),
        (0.53, 0.42, "Date", sld.project.date),
        (0.03, 0.15, "Page", f"{sld.page.size} {sld.page.orientation}"),
        (0.53, 0.15, "Title", "Single line diagram"),
    ]
    for x, y, k, v in cells:
        ax.text(x, y + 0.06, k, fontsize=fs - 1.5, color=BOX_COLOR, va="center")
        ax.text(x, y - 0.06, v, fontsize=fs, va="center")


def _bus_tag(sld: SLD, bid: str, contd: bool) -> str:
    bb = next(b for b in sld.busbar_sections if b.id == bid)
    mat = "COPPER" if bb.material == "CU" else "ALUMINIUM"
    ph = "SPN" if sld.supply.voltage == "230V_1PH" else "TPN"
    cd = rules()["busbar"]["current_density"][bb.material]
    return (f"{bid}: {bb.rating_a}A {ph}{' (contd.)' if contd else ''}\n"
            f"HD {mat} BUSBAR\n"
            f"{bb.neutral} NEUTRAL\n≤{cd:g}A/sqmm")


def render(sld: SLD, out_path: Path, regions: dict[str, list[float]] | None = None) -> Path:
    """Render the SLD to a JPG (and a vector PDF next to it) at the chosen page size. Returns the JPG path.
    regions: filled with where each part of the panel is on the JPG ({"S1:BRK": [x, y, w, h]}, fractions of
    the page from its top-left corner), so the app can highlight a part."""
    pw, ph = _page_inches(sld)
    cfg = options()["drawing"]
    # big sheets (A1 / A0): fewer dots per inch for the JPG preview; the PDF is vector anyway
    dpi = min(cfg["dpi"], int(math.sqrt(cfg.get("jpg_max_pixels", 60e6) / (pw * ph))))
    mm_in = 1 / 25.4
    box = (pw - 2 * (BORDER_MM + 6) * mm_in, ph - (2 * BORDER_MM + TITLE_H_MM + 12) * mm_in)
    rows = _split_rows(sld, _ordered_sections(sld), box)

    total_w, total_h = _extent(rows)

    fig = plt.figure(figsize=(pw, ph), dpi=dpi, facecolor="white")
    mm = 1 / 25.4
    bl, bb = BORDER_MM * mm / pw, BORDER_MM * mm / ph
    fig.add_artist(Rectangle((bl, bb), 1 - 2 * bl, 1 - 2 * bb, transform=fig.transFigure, fill=False, lw=1.4, ec=INK))
    title_h = (TITLE_H_MM + 6) * mm / ph
    inner = 6 * mm
    ax_rect = (bl + inner / pw, bb + title_h, 1 - 2 * bl - 2 * inner / pw, 1 - 2 * bb - title_h - inner / ph)
    ax = fig.add_axes(ax_rect)
    ax.set_axis_off()

    ax_w_in, ax_h_in = ax_rect[2] * pw, ax_rect[3] * ph
    upi = max(total_w / ax_w_in, total_h / ax_h_in)
    fs = max(MIN_FONT, min(MAX_FONT, LABEL_UNITS / upi * 72 * 1.4))
    p = _P(ax, fs)
    p.pt_per_unit = 72 / upi
    _draw_panel(p, sld, rows)

    span_w, span_h = ax_w_in * upi, ax_h_in * upi
    off_x = (span_w - total_w) / 2
    off_y = (span_h - total_h) / 2
    ax.set_xlim(-off_x, span_w - off_x)
    ax.set_ylim(-span_h + off_y + 0.5, off_y + 0.5)
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()
    _put_row_texts(fig, p)

    _title_block(fig, sld, pw, ph)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi, facecolor="white", format="jpg", pil_kwargs={"quality": 92})
    if regions is not None:
        regions.update(_regions(fig, p))
    # the same drawing as a vector PDF at the real page size (print / CAD markup / Edit PDF)
    fig.savefig(out_path.with_suffix(".pdf"), facecolor="white", format="pdf")
    plt.close(fig)
    return out_path


def _put_row_texts(fig: plt.Figure, p: _P) -> None:
    """The typed text of each edited row the app could not read, above its symbol (once the page's
    scale is set). It is part of that symbol's region, so it is highlighted with it."""
    if not p._row_put:
        return
    p.ax.apply_aspect()
    r = fig.canvas.get_renderer()
    inv = p.ax.transData.inverted()
    from matplotlib.transforms import Bbox
    for key, arts, txt in p._row_put:
        boxes = []
        for a in arts:
            try:
                b = a.get_window_extent(r)  # type: ignore[attr-defined]
            except Exception:
                continue
            if all(map(math.isfinite, (b.x0, b.y0, b.x1, b.y1))) and (b.width > 0 or b.height > 0):
                boxes.append(b)
        if not boxes:
            continue
        u = Bbox.union(boxes)
        (x0, y0), (x1, y1) = inv.transform((u.x0, u.y0)), inv.transform((u.x1, u.y1))
        t = txt.strip()
        t = t if len(t) <= 44 else t[:43] + "…"
        lines = textwrap.wrap(t, 22) or [t]
        before = {id(a) for a in p.ax.get_children()}
        p.text((x0 + x1) / 2, y1 + 0.08, "\n".join(lines), size=0.7, ha="center", va="bottom")
        p.regions.setdefault(key, []).extend(a for a in p.ax.get_children() if id(a) not in before)
    p._row_put.clear()


def _regions(fig: plt.Figure, p: _P) -> dict[str, list[float]]:
    """Box round what was drawn for each marked part, as fractions of the page (top-left origin)."""
    from matplotlib.transforms import Bbox
    r = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    out: dict[str, list[float]] = {}
    for key, arts in p.regions.items():
        boxes = []
        for a in arts:
            try:
                b = a.get_window_extent(r)  # type: ignore[attr-defined]
            except Exception:
                continue
            if all(map(math.isfinite, (b.x0, b.y0, b.x1, b.y1))) and (b.width > 0 or b.height > 0):
                boxes.append(b)
        if boxes:
            u = Bbox.union(boxes)
            out[key] = [round(float(v), 5) for v in (u.x0 / W, 1 - u.y1 / H, u.width / W, u.height / H)]
    return out


def _draw_panel(p: _P, sld: SLD, rows: list[Row], ox: float = 0.0, oy: float = 0.0) -> None:
    """Draw one panel's rows with their top-left corner at (ox, oy) in drawing units (y grows upward,
    so the rows go down from oy). render() draws one panel at (0, 0); render_set() places several."""
    p.row_text = dict(sld.row_text)
    p.swaps = {k: list(v) for k, v in sld.swaps.items()}
    row_h = [TOP_PAD + _top_h(r) + _bot_h(r) for r in rows]
    bus_ids = [b.id for b in sld.busbar_sections]
    seen_bus: set[str] = set()
    y_top = oy
    for ri, (row, rh) in enumerate(zip(rows, row_h)):
        top_y = y_top - TOP_PAD
        bus_y = top_y - _top_h(row)
        bottom = y_top - rh
        gland_y = top_y - _end_h(row)            # top panel edge: outgoing cables leave the board here
        box_bottom = bus_y - _inner_below(row)   # bottom panel edge: the incomer enters here
        groups = _groups(row)
        x = ox + 1.0
        # Reference: ONE dash-dot box round the whole board, name at its bottom-left
        p.ax.add_patch(Rectangle((x, box_bottom), _row_w(row), gland_y - box_bottom, fill=False, lw=0.7, ec=BOX_COLOR,
                               ls=PANEL_EDGE))
        title = sld.project.name + (" (contd.)" if ri else "")
        p.text(x + 0.35, box_bottom + 0.35, title, size=1.15, ha="left", va="bottom", weight="bold")
        spans: dict[str, list[float]] = {}
        couplers: list[tuple[float, float, Section]] = []
        for g in groups:
            if g.coupler is not None:
                couplers.append((x, x + g.w, g.coupler))
                x += g.w
                continue
            sp = spans.setdefault(g.busbar, [x, x + g.w])
            sp[0], sp[1] = min(sp[0], x), max(sp[1], x + g.w)
            # outgoing ways along the busbar, incomer / metering centred under them
            cx = x + (g.w - g.top_w) / 2
            for col in g.top:
                col.x = cx + col.left
                if col.kind == "FDR":
                    _draw_feeder(p, col.x, bus_y, gland_y, top_y, col.payload)  # type: ignore[arg-type]
                elif col.kind == "MOT":
                    _draw_motor(p, col.x, bus_y, gland_y, top_y, col.payload, sld)
                elif col.kind == "EMPTY":
                    p.text(col.x, bus_y + 1.5, "(empty)", ha="center", va="center", color=BOX_COLOR)
                cx += col.w
            cx = x + (g.w - g.below_w) / 2
            for col in g.below:
                col.x = cx + col.left
                _draw_below(p, col.x, bus_y, col.section, sld, box_bottom)
                cx += col.w
            x += g.w

        for bid, (x0, x1) in spans.items():
            with p.mark("BUS"):
                p.line(x0 + 0.2, bus_y, x1 - 0.2, bus_y, lw=3.0)
            # busbar text under the busbar at the left of its run (reference)
            p.text(x0 + SEC_PAD, bus_y - 0.3, _bus_tag(sld, bid, bid in seen_bus), size=0.8, ha="left", va="top")
            seen_bus.add(bid)

        for cx0, cx1, s in couplers:
            left = spans.get(bus_ids[0], [cx0, cx0])[1] - 0.2
            right = spans.get(bus_ids[-1], [cx1, cx1])[0] + 0.2
            with p.mark("COUPLER"):
                _draw_coupler(p, left, right, bus_y, s.params)  # type: ignore[arg-type]

        y_top = bottom - ROW_GAP


# ================================================================== several panels: one PDF, many sheets

SET_FONT = 6.0     # text size (pt) panels are drawn at on a shared sheet: readable when printed
SET_GAP = 3.0      # drawing units between panels on a sheet


def _fit_width(sld: SLD, max_w: float) -> list[Row]:
    """The panel's rows (its own page's row rule); a board too wide for the sheet wraps into more rows."""
    sections = _ordered_sections(sld)
    rows = _split_rows(sld, sections)
    n = len(rows)
    total = sum(_n_cols(s) for s in sections)
    while _extent(rows)[0] > max_w and n < total:
        n += 1
        rows = _split_rows_n(sections, n)
    return rows


def _pack(slds: list[SLD], cap_w: float, cap_h: float) -> list[list[tuple[SLD, list[Row], float, float]]]:
    """Shelf packing in drawing order: left to right, then the next row, then the next sheet.
    Returns per sheet: (panel, its rows, x, y from the sheet's top-left) in drawing units."""
    sheets: list[list[tuple[SLD, list[Row], float, float]]] = [[]]
    x = y = shelf = 0.0
    for s in slds:
        rows = _fit_width(s, cap_w)
        w, h = _extent(rows)
        if x > 0 and x + w > cap_w:
            x, y, shelf = 0.0, y + shelf + SET_GAP, 0.0
        if sheets[-1] and y + h > cap_h:
            sheets.append([])
            x = y = shelf = 0.0
        sheets[-1].append((s, rows, x, y))
        x += w + SET_GAP
        shelf = max(shelf, h)
    return sheets


def set_sheets(slds: list[SLD], size: str, orientation: str = "landscape") -> int:
    """How many sheets of this size the panels need at the readable set text size (SET_FONT)."""
    from schema import Page
    pw, ph = _page_inches(slds[0].model_copy(update={"page": Page(size=size, orientation=orientation)}))
    mm = 1 / 25.4
    ax_w_in = pw - 2 * (BORDER_MM + 6) * mm
    ax_h_in = ph - (2 * BORDER_MM + TITLE_H_MM + 12) * mm
    upi = LABEL_UNITS * 72 * 1.4 / SET_FONT
    return len(_pack(slds, ax_w_in * upi, ax_h_in * upi))


def render_set(slds: list[SLD], out_path: Path, size: str = "A1", orientation: str = "landscape",
               title: str = "", drawing_no: str = "",
               one_sheet: bool = False,
               regions: list[dict[str, dict[str, list[float]]]] | None = None) -> tuple[Path, list[Path], list[list[str]]]:
    """Several panels on as few sheets as they fit, all at one text size (SET_FONT): small boards sit
    side by side and in rows on one sheet, more sheets follow when one is full. A board that does not
    fit a sheet at that size gets a sheet of its own, drawn smaller. one_sheet: shrink the text (to
    half at most) so every board fits one sheet, as on a consultant's board schedule.
    Writes one multi-page vector PDF (out_path with .pdf), a JPG per sheet (out_path_p1.jpg ...) and a
    small preview of each (out_path_p1_s.jpg ...).
    regions: filled with one entry per sheet: {panel name: {part key: [x, y, w, h]}} on that sheet's JPG
    (as render() gives them for one panel), so the app can highlight a panel's part on the sheet.
    Returns (pdf, jpgs, panel names per sheet)."""
    from matplotlib.backends.backend_pdf import PdfPages

    from schema import Page, Project

    page = Page(size=size, orientation=orientation)
    head = slds[0].model_copy(update={"page": page})
    pw, ph = _page_inches(head)
    cfg = options()["drawing"]
    dpi = min(cfg["dpi"], int(math.sqrt(cfg.get("jpg_max_pixels", 60e6) / (pw * ph))))
    mm = 1 / 25.4
    bl, bb = BORDER_MM * mm / pw, BORDER_MM * mm / ph
    title_h = (TITLE_H_MM + 6) * mm / ph
    inner = 6 * mm
    ax_rect = (bl + inner / pw, bb + title_h, 1 - 2 * bl - 2 * inner / pw, 1 - 2 * bb - title_h - inner / ph)
    ax_w_in, ax_h_in = ax_rect[2] * pw, ax_rect[3] * ph
    upi_set = LABEL_UNITS * 72 * 1.4 / SET_FONT          # drawing units per inch at SET_FONT
    cap_w, cap_h = ax_w_in * upi_set, ax_h_in * upi_set  # what one sheet holds at that size

    sheets = _pack(slds, cap_w, cap_h)
    if one_sheet and len(sheets) > 1:
        # like a consultant's board schedule: every board on one big sheet, text smaller if it has to be
        # (down to half of SET_FONT); only a set that still does not fit goes on to more sheets
        for k in (1.15, 1.3, 1.5, 1.75, 2.0):
            if len(smaller := _pack(slds, cap_w * k, cap_h * k)) == 1:
                sheets, upi_set = smaller, upi_set * k
                break
    if len(sheets) == 1:
        # everything fits one sheet: draw it as big as the sheet allows instead of leaving half of it empty
        for k in (2.0, 1.75, 1.5, 1.3, 1.15):
            if len(bigger := _pack(slds, cap_w / k, cap_h / k)) == 1:
                sheets, upi_set = bigger, upi_set / k
                break

    pdf_path = out_path.with_suffix(".pdf")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    jpgs: list[Path] = []
    names: list[list[str]] = []
    with PdfPages(pdf_path) as pdf:
        for si, sheet in enumerate(sheets, 1):
            fig = plt.figure(figsize=(pw, ph), dpi=dpi, facecolor="white")
            fig.add_artist(Rectangle((bl, bb), 1 - 2 * bl, 1 - 2 * bb, transform=fig.transFigure, fill=False,
                                     lw=1.4, ec=INK))
            ax = fig.add_axes(ax_rect)
            ax.set_axis_off()
            used_w = max(px + _extent(r)[0] for _, r, px, _ in sheet)
            used_h = max(py + _extent(r)[1] for _, r, _, py in sheet)
            upi = max(upi_set, used_w / ax_w_in, used_h / ax_h_in)     # only an oversize board is drawn smaller
            fs = max(MIN_FONT, min(MAX_FONT, LABEL_UNITS / upi * 72 * 1.4))
            painters: list[tuple[str, _P]] = []    # one painter per panel: each keeps its own part keys (S1:BRK ...)
            for s, rows, px, py in sheet:
                p = _P(ax, fs)
                _draw_panel(p, s, rows, px, -py)
                painters.append((s.project.name, p))
            span_w, span_h = ax_w_in * upi, ax_h_in * upi
            off_x = (span_w - used_w) / 2                              # centred across, from the top down
            ax.set_xlim(-off_x, span_w - off_x)
            ax.set_ylim(-span_h + 0.5, 0.5)
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            for _, pp in painters:
                _put_row_texts(fig, pp)
            sheet_txt = f"sheet {si} of {len(sheets)}" if len(sheets) > 1 else ""
            name = " - ".join(t for t in (title or head.project.name, sheet_txt) if t)
            _title_block(fig, head.model_copy(update={"project": Project(
                name=name, drawing_no=drawing_no or head.project.drawing_no, date=head.project.date)}), pw, ph)
            jpg = out_path.with_name(f"{out_path.stem}_p{si}.jpg")
            fig.savefig(jpg, dpi=dpi, facecolor="white", format="jpg", pil_kwargs={"quality": 90})
            if regions is not None:
                regions.append({name: _regions(fig, pp) for name, pp in painters})
            # small preview for the chat (name_pN_s.jpg); the full JPG / PDF are for download and print
            fig.savefig(jpg.with_name(f"{jpg.stem}_s.jpg"), dpi=max(20, int(1400 / pw)), facecolor="white",
                        format="jpg", pil_kwargs={"quality": 85})
            pdf.savefig(fig, facecolor="white")
            plt.close(fig)
            jpgs.append(jpg)
            names.append([s.project.name for s, *_ in sheet])
    return pdf_path, jpgs, names
