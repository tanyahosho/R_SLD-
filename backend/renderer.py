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
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Arc, Circle, Rectangle  # noqa: E402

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
    return BRK_H + sum(SLOT[e] for e in f.extras) + FDR_TAIL - FDR_END  # type: ignore[attr-defined]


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
        if p.elr:
            out.append("ELR")
        if p.protection:
            out.append("PROT")
        out.append("BRK")
        if p.lamps:
            out.append("LAMPS_B")
    elif isinstance(p, IncomerParams):
        if p.av_meters:
            out.append("VMETER")
        elif p.lamps:
            out.append("LAMPS")
        if p.av_meters:
            out.append("AMETER")
        if p.mfm:
            out.append("DM")
        if p.elr:
            out.append("ELR")
        if p.protection and p.breaker in ("ACB", "MCCB"):
            out.append("PROT")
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
           "SPD_TOP": 1.1, "DM_R": 1.9, "ELR": 2.3, "LAMPS_B": 1.2}


def _sub_board(p: IncomerParams) -> bool:
    """An MCCB / isolator incomer without ammeter / voltmeter: drawn like the reference sub boards
    (SB.L1.02 ...). ACB main switchboard incomers keep the main switchboard layout (incomer.png)."""
    return p.breaker != "ACB" and not p.av_meters


def _below_h(s: Section) -> float:
    slots = _below_slots(s)
    extra = 0.8 if isinstance(s.params, IncomerParams) and s.params.av_meters and s.params.lamps else 0.0
    return BUS_LABEL_GAP + sum(BELOW_H[k] for k in slots) + extra + 0.6


def _columns(s: Section) -> list[Column]:
    if s.type == "INCOMER":
        return [Column(s, "INC", s.params, INC_L, INC_R)]
    if s.type == "METERING":
        return [Column(s, "MET", s.params, INC_L, INC_R)]
    if s.type == "BUS_COUPLER":
        return [Column(s, "BC", s.params, BC_W / 2, BC_W / 2)]
    if s.type == "OUTGOING":
        return [Column(s, "FDR", f, FDR_L_EXTRA if f.extras else FDR_L_PLAIN, FDR_R) for f in s.feeders] \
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

class _P:
    """Primitive symbols on one matplotlib axes. y grows upward."""

    def __init__(self, ax: plt.Axes, fs: float) -> None:
        self.ax, self.fs = ax, fs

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


def _dm_group(p: _P, x: float, cy: float, ct_label: str, link: str = "EMS") -> None:
    """CT coil + DM (with EMS / BMS) on the left + 2A fuse supply."""
    p.coil(x, cy, ct_label)
    p.line(x, cy, x - 0.95, cy, lw=0.7)
    p.box(x - 1.5, cy, 1.1, 0.62, "DM", size=0.75, lid=True)
    p.box(x - 2.45, cy - 0.04, 0.8, 0.45, link, size=0.65, lid=True)
    p.line(x - 1.5, cy - 0.31, x - 1.5, cy - 0.75, lw=0.7)
    p.line(x - 1.5, cy - 0.75, x, cy - 0.75, lw=0.7)
    p.fuse(x - 0.7, cy - 0.75, label="2A")


def _dm_group_right(p: _P, x: float, cy: float, ct_label: str, link: str) -> None:
    """Sub-board incomer metering (reference SB.L1.02): CT coil on the left of the line with its label
    left of it, DM to the right with its EMS / BMS box, 2A fuse supply under the DM."""
    r = 0.13
    for dy in (r, -r):
        p.ax.add_patch(Arc((x, cy + dy), 2 * r, 2 * r, theta1=90, theta2=270, lw=0.8, color=INK))
    p.text(x - 0.35, cy, ct_label, size=0.8, ha="right", va="center")
    p.line(x, cy, x + 0.95, cy, lw=0.7)
    p.box(x + 1.5, cy, 1.1, 0.62, "DM", size=0.75, lid=True)
    p.line(x + 2.05, cy, x + 2.35, cy, lw=0.7)
    p.box(x + 2.75, cy, 0.8, 0.45, link, size=0.65)
    p.line(x + 1.5, cy - 0.31, x + 1.5, cy - 0.75, lw=0.7)
    p.line(x + 1.5, cy - 0.75, x, cy - 0.75, lw=0.7)
    p.fuse(x + 0.7, cy - 0.75, label="2A")


def _spd_left(p: _P, x: float, sy: float) -> None:
    """Lightning surge arrester on the left of the line, next to the busbar (reference SB boards):
    back-up fuse, the arrester box, earth, and the name to its left."""
    p.line(x, sy, x - 0.95, sy, lw=0.7)
    p.fuse(x - 0.5, sy)
    bx = x - 1.25
    p.ax.add_patch(Rectangle((bx - 0.16, sy - 0.13), 0.32, 0.26, fill=False, lw=0.7, ec=INK))
    p.line(bx - 0.16, sy - 0.13, bx + 0.16, sy + 0.13, lw=0.6)
    p.line(bx - 0.16, sy + 0.13, bx + 0.16, sy - 0.13, lw=0.6)
    p.line(bx - 0.16, sy, bx - 0.34, sy, lw=0.7)
    for i, hh in enumerate((0.36, 0.24, 0.12)):
        p.line(bx - 0.34 - i * 0.1, sy - hh / 2, bx - 0.34 - i * 0.1, sy + hh / 2, lw=0.8)
    p.text(bx - 0.75, sy, "LIGHTNING SURGE\nARRESTOR (CL 2)", size=0.7, ha="right", va="center")


def _incomer_elr(p: _P, x: float, zy: float, brk_y: float) -> None:
    """ZCT on the incomer line, ELR below-left of it, S/T under the ELR, dashed trip down to the breaker."""
    p.zct(x, zy)
    ex = x - 1.3
    p.line(x - 0.12, zy, ex, zy, lw=0.7)
    p.line(ex, zy, ex, zy - 0.55, lw=0.7)
    p.box(ex, zy - 0.77, 0.85, 0.44, "ELR", size=0.65)
    p.line(ex, zy - 0.99, ex, zy - 1.35, lw=0.7)
    p.box(ex, zy - 1.55, 0.62, 0.4, "S/T", size=0.6)
    p.line(ex, zy - 1.75, ex, brk_y, lw=0.7, ls=(0, (3, 2)))
    p.arrow(ex, brk_y, x - 0.04, brk_y, dashed=True)


def _relay_group(p: _P, x: float, cy: float, rating: int, brk_y: float) -> None:
    """Protection CT + IDMTL O/C + IDMTL/DTL E/F + S/T + T/L, T/L arrow to the breaker at brk_y."""
    p.coil(x, cy, f"4x{rating}/\n5A CT\nCL 5P 10.\n15VA")
    oc, ef = x - 1.05, x - 2.15
    p.line(x, cy, oc + 0.28, cy, lw=0.7)
    p.line(oc - 0.28, cy, ef + 0.28, cy, lw=0.7)
    p.split_box(oc, cy, "O", "C")
    p.split_box(ef, cy, "E", "F")
    p.text(oc, cy + 0.38, "IDMTL", size=0.6, ha="center", va="bottom")
    p.text(ef, cy + 0.38, "DTL", size=0.6, ha="center", va="bottom")
    sy = cy - 1.0
    p.line(oc, cy - 0.28, oc, sy + 0.2, lw=0.7)
    p.line(ef, cy - 0.28, ef, sy + 0.2, lw=0.7)
    p.box(ef, sy, 0.62, 0.4, "S/T", size=0.6)
    p.box(oc, sy, 0.62, 0.4, "T/L", size=0.6)
    p.line(ef + 0.31, sy, oc - 0.31, sy, lw=0.7)
    p.line(oc, sy - 0.2, oc, brk_y - 0.12, lw=0.7)
    p.arrow(oc, brk_y - 0.12, x - 0.06, brk_y - 0.12)


def _lamps(p: _P, x: float, cy: float) -> None:
    p.line(x, cy, x - 2.75, cy, lw=0.7)
    p.fuse(x - 0.65, cy, label="2A")
    for i, n in enumerate(("L1", "L2", "L3")):
        lx = x - 2.75 + i * 0.6
        p.lamp(lx, cy)
        p.text(lx, cy + 0.3, n, size=0.65, ha="center", va="bottom")


# ================================================================== columns

def _draw_out(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, *, oid: str, btype: str, label: str,
              rating: int, extras: list[str], end: str, name: str, spare: bool = False) -> None:
    """One outgoing way, bottom to top: breaker, extras, cable to the panel edge (gland), end symbol, label.

    end: LOAD (arrow), DB / SB / MCC (legend block), TAG (arrow + tag circle), ISOL (equipment isolator).
    """
    brk_y = _breaker(p, x, bus_y, btype, label, dashed=spare)
    y = bus_y + BRK_H
    for e in FDR_ORDER:
        if e not in extras:
            continue
        h = SLOT[e]
        p.line(x, y, x, y + h)
        if e == "PROTECTION":
            _relay_group(p, x, y + h - 0.5, rating, brk_y)
        elif e == "ELR":
            zy = y + h - 0.45
            p.zct(x, zy)
            ex, ey = x - 1.45, zy - 0.75
            p.line(x, zy, ex, zy, lw=0.7)
            p.line(ex, zy, ex, ey + 0.22, lw=0.7)
            p.box(ex, ey, 0.85, 0.44, "ELR", size=0.65)
            # dashed trip arrow down to the breaker
            p.line(ex + 0.42, ey, x - 0.42, ey, lw=0.7, ls=(0, (3, 2)))
            p.line(x - 0.42, ey, x - 0.42, brk_y + 0.14, lw=0.7, ls=(0, (3, 2)))
            p.arrow(x - 0.42, brk_y + 0.14, x - 0.04, brk_y + 0.14, dashed=True)
        elif e == "METERING":
            _dm_group(p, x, y + h - 0.6, f"{rating}/5A\nCT CL0.5\n15VA")
        elif e == "LAMPS":
            _lamps(p, x, y + h / 2)
        y += h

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
    _draw_out(p, x, bus_y, gland_y, top_y, oid=f.id, btype=f.type, label=breaker_label(f.type, f.rating_a, f.trip, f.poles),
              rating=f.rating_a, extras=f.extras, end=f.load_type, name=f.load_name,
              spare=f.load_name.strip().lower() == "spare")


def _draw_motor(p: _P, x: float, bus_y: float, gland_y: float, top_y: float, m: object, sld: SLD) -> None:
    """Reference style: the panel only has the MCCB feeding the motor control panel (CP);
    the starter is inside the CP, so the SLD shows MCCB -> cable -> isolator at the CP."""
    poles = 2 if sld.supply.voltage == "230V_1PH" else 3
    a = motor_feeder_mccb(m.kw)  # type: ignore[attr-defined]
    name = _motor_name(m)
    _draw_out(p, x, bus_y, gland_y, top_y, oid=m.id, btype="MCCB", label=breaker_label("MCCB", a, a, poles),  # type: ignore[attr-defined]
              rating=a, extras=m.extras, end="ISOL", name=name)  # type: ignore[attr-defined]


def _draw_below(p: _P, x: float, bus_y: float, s: Section, sld: SLD, box_bottom: float) -> None:
    """Incomer / metering devices hanging below the busbar (incomer power flows up)."""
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
        h = BELOW_H[k] + (0.8 if k == "VMETER" and is_inc and prm.lamps else 0)  # type: ignore[union-attr]
        if k == "BRK":
            brk_y = yy - h / 2
        yy -= h
    for k in slots:
        h = BELOW_H[k] + (0.8 if k == "VMETER" and is_inc and prm.lamps else 0)  # type: ignore[union-attr]
        bottom = y - h
        if k != "BRK":
            p.line(x, y, x, bottom)
        if k == "VMETER":
            vy = y - 0.5
            p.line(x, vy, x - 2.25, vy, lw=0.7)
            p.fuse(x - 0.65, vy, label="2A")
            p.selector(x - 1.45, vy)
            p.text(x - 1.45, vy - 0.22, "VS", size=0.65, ha="center", va="top")
            p.meter(x - 2.25, vy, "V")
            p.text(x - 2.6, vy, "0-500V", size=0.75, ha="right", va="center")
            if is_inc and prm.lamps:  # type: ignore[union-attr]
                ly = vy - 0.85
                p.line(x - 1.05, vy, x - 1.05, ly, lw=0.7)
                p.line(x - 1.05, ly, x - 1.6, ly, lw=0.7)
                for i, n in enumerate(("L1", "L2", "L3")):
                    lx = x - 3.2 + i * 0.6
                    p.lamp(lx, ly)
                    p.text(lx, ly - 0.28, n, size=0.65, ha="center", va="top")
                p.line(x - 3.2, ly, x - 1.6, ly, lw=0.7)
        elif k == "LAMPS":
            _lamps(p, x, y - h / 2)
        elif k == "AMETER":
            ay = y - 0.7
            p.coil(x, ay, f"3x{ct}/5A CT\nCL1.0 15VA")
            p.line(x, ay, x - 2.25, ay, lw=0.7)
            p.selector(x - 1.2, ay)
            p.text(x - 1.2, ay + 0.2, "AS", size=0.65, ha="center", va="bottom")
            p.meter(x - 2.25, ay, "A")
            p.text(x - 2.6, ay, f"0-{ct}A", size=0.75, ha="right", va="center")
            p.line(x - 2.25, ay - 0.26, x - 2.25, ay - 0.8, lw=0.7)
            p.line(x - 2.25, ay - 0.8, x, ay - 0.8, lw=0.7)
            p.fuse(x - 1.2, ay - 0.8, label="2A")
        elif k == "DM":
            _dm_group(p, x, y - 0.65, f"{prm.ct_ratio}\nCT CL0.5\n15VA",  # type: ignore[union-attr]
                      getattr(prm, "dm_link", "EMS"))
        elif k == "DM_R":
            n_ct = 4 if getattr(prm, "poles", 4) == 4 else 3
            _dm_group_right(p, x, y - 0.75, f"{n_ct}X{prm.ct_ratio} CT\nCL0.5 15VA", prm.dm_link)  # type: ignore[union-attr]
        elif k == "SPD_TOP":
            _spd_left(p, x, y - 0.5)
        elif k == "ELR":
            _incomer_elr(p, x, y - 0.45, brk_y)
        elif k == "LAMPS_B":
            _lamps(p, x, y - h / 2)
        elif k == "PROT":
            _relay_group(p, x, y - 0.75, prm.rating_a, brk_y)  # type: ignore[union-attr]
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
            p.text(x + 0.4, sy - 0.3, "LIGHTNING SURGE\nARRESTOR (CL 2)", size=0.7, ha="left", va="top")
        y = bottom
    if is_inc:
        _draw_source(p, x, y, box_bottom, sld)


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


def render(sld: SLD, out_path: Path) -> Path:
    """Render the SLD to a JPG (and a vector PDF next to it) at the chosen page size. Returns the JPG path."""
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
    _draw_panel(p, sld, rows)

    span_w, span_h = ax_w_in * upi, ax_h_in * upi
    off_x = (span_w - total_w) / 2
    off_y = (span_h - total_h) / 2
    ax.set_xlim(-off_x, span_w - off_x)
    ax.set_ylim(-span_h + off_y + 0.5, off_y + 0.5)
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()

    _title_block(fig, sld, pw, ph)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi, facecolor="white", format="jpg", pil_kwargs={"quality": 92})
    # the same drawing as a vector PDF at the real page size (print / CAD markup / Edit PDF)
    fig.savefig(out_path.with_suffix(".pdf"), facecolor="white", format="pdf")
    plt.close(fig)
    return out_path


def _draw_panel(p: _P, sld: SLD, rows: list[Row], ox: float = 0.0, oy: float = 0.0) -> None:
    """Draw one panel's rows with their top-left corner at (ox, oy) in drawing units (y grows upward,
    so the rows go down from oy). render() draws one panel at (0, 0); render_set() places several."""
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
            p.line(x0 + 0.2, bus_y, x1 - 0.2, bus_y, lw=3.0)
            # busbar text under the busbar at the left of its run (reference)
            p.text(x0 + SEC_PAD, bus_y - 0.3, _bus_tag(sld, bid, bid in seen_bus), size=0.8, ha="left", va="top")
            seen_bus.add(bid)

        for cx0, cx1, s in couplers:
            left = spans.get(bus_ids[0], [cx0, cx0])[1] - 0.2
            right = spans.get(bus_ids[-1], [cx1, cx1])[0] + 0.2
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


def render_set(slds: list[SLD], out_path: Path, size: str = "A1", orientation: str = "landscape",
               title: str = "", drawing_no: str = "",
               one_sheet: bool = False) -> tuple[Path, list[Path], list[list[str]]]:
    """Several panels on as few sheets as they fit, all at one text size (SET_FONT): small boards sit
    side by side and in rows on one sheet, more sheets follow when one is full. A board that does not
    fit a sheet at that size gets a sheet of its own, drawn smaller. one_sheet: shrink the text (to
    half at most) so every board fits one sheet, as on a consultant's board schedule.
    Writes one multi-page vector PDF (out_path with .pdf), a JPG per sheet (out_path_p1.jpg ...) and a
    small preview of each (out_path_p1_s.jpg ...).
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
            p = _P(ax, fs)
            for s, rows, px, py in sheet:
                _draw_panel(p, s, rows, px, -py)
            span_w, span_h = ax_w_in * upi, ax_h_in * upi
            off_x = (span_w - used_w) / 2                              # centred across, from the top down
            ax.set_xlim(-off_x, span_w - off_x)
            ax.set_ylim(-span_h + 0.5, 0.5)
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            sheet_txt = f"sheet {si} of {len(sheets)}" if len(sheets) > 1 else ""
            name = " - ".join(t for t in (title or head.project.name, sheet_txt) if t)
            _title_block(fig, head.model_copy(update={"project": Project(
                name=name, drawing_no=drawing_no or head.project.drawing_no, date=head.project.date)}), pw, ph)
            jpg = out_path.with_name(f"{out_path.stem}_p{si}.jpg")
            fig.savefig(jpg, dpi=dpi, facecolor="white", format="jpg", pil_kwargs={"quality": 90})
            # small preview for the chat (name_pN_s.jpg); the full JPG / PDF are for download and print
            fig.savefig(jpg.with_name(f"{jpg.stem}_s.jpg"), dpi=max(20, int(1400 / pw)), facecolor="white",
                        format="jpg", pil_kwargs={"quality": 85})
            pdf.savefig(fig, facecolor="white")
            plt.close(fig)
            jpgs.append(jpg)
            names.append([s.project.name for s, *_ in sheet])
    return pdf_path, jpgs, names
