"""Edit PDF symbol library: how each symbol is drawn when it is added to a drawing or replaces
another symbol. Shapes follow config/symbol_legend.yaml (the consultant legend) and renderer.py.

Every symbol is built in a local "view" frame (u to the right on screen, v down on screen) around
its centre, then mapped to unrotated page space with the page's own directions, so rotated pages
come out right. The shape a component uses is set in config/components.yaml (symbol.shape).

Shapes:
    circle    meter circle with its letter (A, V, Hz)
    box       box with its letters (MFM, DM, ELR, S/T); lid: true adds the meter lid line
    fuse      thin box on the wire; a rating ("2A") is written beside it
    lamp      one indicator lamp: circle with four short rays
    lamps     three phase indicating lamps on one wire, L1 L2 L3 under them
    selector  small circle with a slash (AS / VS), name above it
    split     relay square split by a diagonal (O/C, E/F), name above it
    coil      CT coil (two half circles on the wire), name beside it
    zct       zero sequence CT: zig-zag core across the wire (wire drawn through), name beside it
    spd       surge arrester: box with a cross and an earth under it
    bump      MCB / MCCB half circle on the wire, name beside it
    acb       ACB cross on the wire, name beside it
    isolator  isolator: open blade on the wire, name beside it
    meters    three meter circles in a row, joined by the wire (maximum demand ammeter: A A A)
    ats       box with a change-over switch inside (ATS, ATS c/w bypass), name beside it
    interlock bar on a stem (mechanical & electrical interlock), name beside it
    contactor open contact (two small circles) on the wire with a bar beside it
    tapoff    small box on the wire with a short tap line
    photocell circle with a loop inside, wire in and out
    cartridge surge arrester with pluggable cartridge: box with a triangle and a bar
    dot       BI connector: dot on the wire, name above it
    plugin    plug-in MCCB: bump with plug chevrons above it
    motorized motorized MCCB: circle M, dashed link to the bump on the wire
A symbol may also have a prefix written before it ("D" of a digital relay).
Reference drawings of every component and its variants: reference_sld/component_symbol_types_*.png
"""
from __future__ import annotations

import math
from typing import Any, Callable

import pymupdf

FONT = "helv"
SHAPES = ("circle", "box", "fuse", "lamp", "lamps", "selector", "split", "coil", "zct", "spd", "bump", "acb",
          "isolator", "meters", "ats", "interlock", "contactor", "tapoff", "photocell", "cartridge", "dot", "plugin",
          "motorized", "custom")      # custom: a symbol the user added from a photo (config/symbols/<key>.json)
METER_STEP = 2.05     # meters: centre-to-centre distance of the circles, in circle diameters
ROUND = {"circle", "lamp", "selector"}          # wires meet these on a circle, the rest on their box
# devices that sit in a wire: the default direction of that wire in the view frame
THROUGH = {"zct"}                                 # the wire is drawn straight through the symbol
INLINE = {"fuse": "u", "bump": "v", "acb": "v", "isolator": "v", "coil": "v", "zct": "v", "contactor": "v",
          "tapoff": "v", "cartridge": "v", "plugin": "v", "photocell": "u", "dot": "u",
          "motorized": "v"}

Pt = pymupdf.Point
TextFn = Callable[..., dict[str, Any]]


def text_width(text: str, size: float, squeeze: float = 0.85) -> float:
    return pymupdf.get_text_length(text, fontname=FONT, fontsize=size) * squeeze


def size(kind: str, sym: dict[str, Any], d: float, fs: float) -> tuple[float, float]:
    """Width (along u) and height (along v) of the symbol body for a symbol of normal size d."""
    if kind == "box":
        return max(d, text_width(sym.get("token") or "", fs) + 0.45 * d), d
    if kind == "custom":
        a = float(sym.get("aspect") or 1.0)
        return (1.2 * d, 1.2 * d / a) if a >= 1 else (1.2 * d * a, 1.2 * d)
    return {
        "circle": (d, d), "fuse": (0.75 * d, 0.25 * d), "lamp": (0.7 * d, 0.7 * d),
        "lamps": (2.7 * d, 0.7 * d), "selector": (0.6 * d, 0.6 * d), "split": (0.9 * d, 0.9 * d),
        "coil": (0.4 * d, d), "zct": (0.9 * d, 1.3 * d), "spd": (0.8 * d, 0.8 * d), "bump": (0.8 * d, 0.8 * d),
        "acb": (0.8 * d, 0.8 * d), "isolator": (0.6 * d, d), "meters": ((1 + 2 * METER_STEP) * d, d),
        "ats": (d, d), "interlock": (0.9 * d, 0.8 * d), "contactor": (0.6 * d, 1.2 * d), "tapoff": (0.8 * d, d),
        "photocell": (1.4 * d, d), "cartridge": (0.8 * d, 1.3 * d), "dot": (1.2 * d, 0.5 * d),
        "plugin": (0.6 * d, 1.3 * d), "motorized": (3.2 * d, 0.9 * d),
    }.get(kind, (d, d))


class _Frame:
    def __init__(self, c: Pt, ux: Pt, uy: Pt, color: tuple[float, float, float], width: float) -> None:
        self.c, self.ux, self.uy, self.color, self.width = c, ux, uy, color, width
        self.ops: list[dict[str, Any]] = []

    def p(self, u: float, v: float) -> Pt:
        return self.c + self.ux * u + self.uy * v

    def poly(self, pts: list[tuple[float, float]], closed: bool = False, fill: bool = False, lw: float = 1.0,
             ink: bool = False) -> None:
        self.ops.append({"op": "poly", "pts": [tuple(self.p(u, v)) for u, v in pts], "closed": closed, "fill": fill,
                         "color": self.color, "width": self.width * lw, "ink": ink})

    def line(self, u0: float, v0: float, u1: float, v1: float, lw: float = 1.0) -> None:
        self.poly([(u0, v0), (u1, v1)], lw=lw)

    def circle(self, u: float, v: float, r: float, fill: bool = True, ink: bool = False) -> None:
        self.ops.append({"op": "circle", "c": tuple(self.p(u, v)), "r": r, "fill": fill, "color": self.color,
                         "width": self.width, "ink": ink})

    def dashed(self, u0: float, v0: float, u1: float, v1: float, n: int = 4) -> None:
        for i in range(n):
            a, b = i / n, (i + 0.55) / n
            self.line(u0 + (u1 - u0) * a, v0 + (v1 - v0) * a, u0 + (u1 - u0) * b, v0 + (v1 - v0) * b, lw=0.8)

    def rect(self, u0: float, v0: float, u1: float, v1: float, fill: bool = True) -> None:
        self.poly([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], closed=True, fill=fill)

    def arc(self, u: float, v: float, r: float, a0: float, a1: float, n: int = 16) -> None:
        """Arc in degrees, 0 = +u, 90 = +v (down on screen)."""
        self.poly([(u + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
                    v + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)])


def draw(kind: str, c: Pt, w: float, h: float, ux: Pt, uy: Pt, sym: dict[str, Any], fs: float,
         color: tuple[float, float, float], width: float, rot: int, squeeze: float,
         text: TextFn, screen: tuple[Pt, Pt] | None = None) -> list[dict[str, Any]]:
    """Ops (poly / circle / text) that draw the symbol centred on c. ux / uy: page directions of
    the symbol's own u and v (turned when a fuse / breaker lies on a sideways wire); screen: page
    directions of screen-right and screen-down, for placing names. sym: token, letters, lid, label,
    rating."""
    sx, sy = screen or (ux, uy)
    f = _Frame(c, ux, uy, color, width)
    texts: list[dict[str, Any]] = []
    tcol = (0, 0, 0) if color is None else color

    def write(u: float, v: float, s: str, size_: float = fs, fit: float | None = None) -> None:
        q = f.p(u, v)
        texts.append(text(pymupdf.Rect(q.x - 0.01, q.y - 0.01, q.x + 0.01, q.y + 0.01), s, size_, tcol, rot,
                          fit=fit, squeeze=squeeze))

    def reach(vec: Pt) -> float:   # half the body's size along a page direction
        return abs(w / 2 * (ux.x * vec.x + ux.y * vec.y)) + abs(h / 2 * (uy.x * vec.x + uy.y * vec.y))

    def put(q: Pt, s: str, size_: float, name: bool = False) -> None:
        texts.append(text(pymupdf.Rect(q.x - 0.01, q.y - 0.01, q.x + 0.01, q.y + 0.01), s, size_, tcol, rot,
                          squeeze=squeeze))
        if name:      # the symbol's name beside it: Edit PDF may move it to a free side (pdf_editor._place_names)
            texts[-1]["name"] = True

    def beside(s: str, size_: float = fs) -> None:   # to the right of the body, on screen
        if s:
            put(c + sx * (reach(sx) + 0.35 * size_ + text_width(s, size_, squeeze) / 2), s, size_, True)

    def above(s: str, size_: float = fs) -> None:    # above the body, on screen
        if s:
            put(c - sy * (reach(sy) + 0.55 * size_), s, size_, True)

    def name(s: str, size_: float = fs) -> None:
        """A device on a sideways wire gets its name above it (the wire runs on both sides),
        anything else to its right."""
        axis = (ux if INLINE.get(kind) == "u" else uy) if kind in INLINE else None
        if axis is not None and abs(axis.x * sx.x + axis.y * sx.y) > 0.5:
            above(s, size_)
        else:
            beside(s, size_)

    hw, hh = w / 2, h / 2
    token = sym.get("token") or ""
    rating = sym.get("rating") or ""     # only when the prompt gave one ("add 2A fuse")

    def named(s: str) -> str:            # a device's name with the rating in front: "63A MCCB"
        return f"{rating} {s}".strip() if rating else s

    if rating and kind in ("circle", "meters", "box", "lamp", "lamps", "selector"):
        # meters write their range on the left ("0-1500A"), like the drawings do
        put(c - sx * (reach(sx) + 0.6 * fs + text_width(rating, fs, squeeze) / 2), rating, fs)
    if kind == "circle":
        f.circle(0, 0, min(hw, hh))
        write(0, 0, token, fit=w * 0.78)
    elif kind == "meters":
        r, step = hh, h * METER_STEP
        for a in (-step, 0.0):
            f.line(a + r, 0, a + step - r, 0)
        for cu in (-step, 0.0, step):
            f.circle(cu, 0, r)
            write(cu, 0, token, fit=h * 0.78)
    elif kind == "box":
        f.rect(-hw, -hh, hw, hh)
        if sym.get("lid"):
            f.line(-hw, -hh + 0.25 * h, hw, -hh + 0.25 * h, lw=0.8)
        write(0, 0.1 * h if sym.get("lid") else 0, token, fit=w * 0.85)
    elif kind == "fuse":
        f.rect(-hw, -hh, hw, hh)
        name(sym.get("rating") or "")
    elif kind in ("lamp", "lamps"):
        r = hh
        centres = [0.0] if kind == "lamp" else [-hw + r, 0.0, hw - r]
        if kind == "lamps":
            for a, b in zip(centres, centres[1:]):
                f.line(a + r, 0, b - r, 0)
        for i, cu in enumerate(centres):
            f.circle(cu, 0, r)
            for ang in (45, 135, 225, 315):
                ca, sa = math.cos(math.radians(ang)), math.sin(math.radians(ang))
                f.line(cu + r * 1.05 * ca, r * 1.05 * sa, cu + r * 1.6 * ca, r * 1.6 * sa, lw=0.8)
            letters = sym.get("letters") or []
            if i < len(letters):
                write(cu, -(r * 1.6 + 0.55 * fs), letters[i], fs * 0.9)
                other = texts.pop().get("origin")
                write(cu, r * 1.6 + 0.55 * fs, letters[i], fs * 0.9)
                if other is not None:
                    texts[-1]["alt"] = other     # the same letter on the other side: Edit PDF may use that side
    elif kind == "selector":
        r = min(hw, hh)
        f.circle(0, 0, r)
        f.line(-r * 1.25, r * 1.25, r * 1.25, -r * 1.25, lw=0.8)
        above(token, fs * 0.9)
    elif kind == "split":
        f.rect(-hw, -hh, hw, hh)
        f.line(-hw, hh, hw, -hh, lw=0.8)
        a, b = (sym.get("letters") or ["", ""])[:2] if len(sym.get("letters") or []) >= 2 else ("", "")
        if a:
            write(-w * 0.22, -h * 0.17, a, fs * 0.7)
        if b:
            write(w * 0.22, h * 0.17, b, fs * 0.7)
        above(named(sym.get("label") or token), fs * 0.85)
    elif kind == "coil":
        r = hh / 2
        f.arc(0, -r, r, -90, 90)
        f.arc(0, r, r, -90, 90)
        name(named(sym.get("label") or token))
    elif kind == "zct":   # legend type 2: the wire runs straight through a zig-zag core
        f.line(0, -hh, 0, hh)
        f.poly([(-hw, -hh * 0.8), (hw, -hh * 0.4), (-hw, 0), (hw, hh * 0.4), (-hw, hh * 0.8)])
        name(named(sym.get("label") or token))
    elif kind == "spd":
        f.rect(-hw, -hh, hw, hh)
        f.line(-hw, -hh, hw, hh, lw=0.8)
        f.line(-hw, hh, hw, -hh, lw=0.8)
        f.line(0, hh, 0, hh + 0.25 * h)
        for i, k in enumerate((0.5, 0.33, 0.16)):
            f.line(-k * w, hh + (0.25 + 0.12 * i) * h, k * w, hh + (0.25 + 0.12 * i) * h)
        name(named(sym.get("label") or token))
    elif kind == "bump":   # the wire runs along v; the half circle bulges to +u
        r = hh
        f.arc(0, 0, r, -90, 90)
        name(named(sym.get("label") or token))
    elif kind == "acb":
        f.line(0, -hh, 0, hh)
        f.line(-hw, -hh, hw, hh)
        f.line(-hw, hh, hw, -hh)
        name(named(sym.get("label") or token))
    elif kind == "isolator":
        f.line(0, -hh, 0, -hh * 0.45)
        f.circle(0, hh * 0.45, 0.08 * h)
        f.line(0, hh * 0.45, hw, -hh * 0.45)
        f.line(0, hh * 0.45 + 0.08 * h, 0, hh)
        name(named(sym.get("label") or token))
    elif kind == "ats":        # box with a change-over switch inside: one pivot, two contacts
        f.rect(-hw, -hh, hw, hh)
        f.line(0, hh, 0, hh * 0.45)
        f.circle(0, hh * 0.35, 0.07 * h)
        f.line(0, hh * 0.3, -hw * 0.5, -hh * 0.45)
        f.line(-hw * 0.5, -hh, -hw * 0.5, -hh * 0.6)
        f.line(hw * 0.5, -hh, hw * 0.5, -hh * 0.6)
        f.circle(-hw * 0.5, -hh * 0.52, 0.06 * h)
        f.circle(hw * 0.5, -hh * 0.52, 0.06 * h)
        name(named(sym.get("label") or token))
    elif kind == "interlock":  # legend type 2: a bar on a stem
        f.line(0, -hh, 0, hh * 0.4, lw=1.6)
        f.line(-hw, hh * 0.4, hw, hh * 0.4, lw=1.6)
        name(named(sym.get("label") or token))
    elif kind == "contactor":  # open contact (two small circles) on the wire, bar beside it
        r = 0.11 * h
        f.line(0, -hh, 0, -0.2 * h - r)
        f.circle(0, -0.2 * h, r)
        f.circle(0, 0.2 * h, r)
        f.line(0, 0.2 * h + r, 0, hh)
        f.line(-hw, -0.25 * h, -hw, 0.25 * h, lw=1.4)
        name(named(sym.get("label") or token))
    elif kind == "tapoff":     # small box on the wire with a short tap line
        f.line(0, -hh, 0, -hh * 0.4)
        f.rect(-hw * 0.5, -hh * 0.4, hw * 0.5, hh * 0.4)
        f.line(0, hh * 0.4, 0, hh)
        f.line(hw * 0.5, 0, hw, 0)
        name(named(sym.get("label") or token))
    elif kind == "photocell":  # circle with a loop inside, wire in and out
        r = hh
        f.line(-hw, 0, -r, 0)
        f.line(r, 0, hw, 0)
        f.circle(0, 0, r)
        f.circle(-0.3 * r, 0, 0.25 * r, fill=False)
        f.circle(0.3 * r, 0, 0.25 * r, fill=False)
        name(named(sym.get("label") or token))
    elif kind == "cartridge":  # surge arrester with pluggable cartridge: box with a triangle and a bar
        f.line(0, -hh, 0, -hh * 0.6)
        f.rect(-hw, -hh * 0.6, hw, hh * 0.6)
        f.poly([(-hw * 0.6, -hh * 0.3), (hw * 0.6, -hh * 0.3), (0, hh * 0.35)], closed=True, fill=False, lw=0.8)
        f.line(-hw * 0.6, hh * 0.38, hw * 0.6, hh * 0.38, lw=1.2)
        f.line(0, hh * 0.6, 0, hh)
        name(named(sym.get("label") or token))
    elif kind == "dot":        # BI connector: a dot on the wire with a short drop
        f.line(-hw, 0, hw, 0)
        f.circle(0, 0, 0.22 * h, ink=True)
        f.line(0, 0, 0, hh)
        above(named(sym.get("label") or token))
    elif kind == "plugin":     # plug-in MCCB: the bump with plug chevrons on the wire above it
        f.line(0, -hh, 0, -0.2 * h)
        for v in (-0.42 * h, -0.3 * h):
            f.poly([(-hw * 0.6, v + 0.08 * h), (0, v - 0.04 * h), (hw * 0.6, v + 0.08 * h)], lw=0.8)
        f.arc(0, 0.15 * h, 0.35 * h, -90, 90)
        f.line(0, 0.5 * h, 0, hh)
        name(named(sym.get("label") or token))
    elif kind == "motorized":  # motorized MCCB: circle M, dashed link to the breaker bump on the wire
        r = hh * 0.55              # the bump sits on the centre (the wire); the motor circle on its left
        f.circle(-hw + r, 0, r)
        write(-hw + r, 0, token or "M", fit=2 * r * 0.78)
        f.dashed(-hw + 2 * r, 0, 0, 0)
        f.arc(0, 0, hh, -90, 90)
        name(named(sym.get("label") or ""))
    elif kind == "custom":     # the user's own symbol: filled outlines (ink), holes white, y of the file is up
        import registry
        out = registry.get().custom_symbol(sym.get("key") or "")
        k = max(w, h)
        f.rect(-hw, -hh, hw, hh)   # white backing (no ink): the wire under it is covered
        f.ops[-1]["color"] = (1, 1, 1)
        # one path, filled even-odd: the holes are part of it, so no separate white piece can be lost
        rings = [[tuple(f.p(x * k, -y * k)) for x, y in pts] for pts in out.get("paths") or [] if len(pts) >= 3]
        if rings:
            f.ops.append({"op": "poly", "pts": rings[0], "rings": rings, "closed": True, "fill": True,
                          "color": f.color, "width": 0.0, "ink": True})
        name(named(sym.get("label") or token))
    if sym.get("prefix"):      # "D" written before a digital relay
        put(c - sx * (reach(sx) + 0.3 * fs + text_width(sym["prefix"], fs, squeeze) / 2), sym["prefix"], fs)
    return f.ops + texts


def apply_ops(page: pymupdf.Page, ops: list[dict[str, Any]]) -> None:
    """Draw the poly / circle ops (white fill where asked), in order."""
    for o in ops:
        fill = (o["color"] if o.get("ink") else (1, 1, 1)) if o.get("fill") else None
        if o["op"] == "poly" and o.get("rings"):     # a custom symbol: outlines with holes, filled even-odd
            sh = page.new_shape()
            for ring in o["rings"]:
                sh.draw_polyline([Pt(p) for p in ring + [ring[0]]])
            sh.finish(color=None, fill=o["color"], even_odd=True, closePath=True)
            sh.commit(overlay=True)
        elif o["op"] == "poly":
            page.draw_polyline([Pt(p) for p in o["pts"]], color=o["color"], fill=fill, width=o["width"],
                               closePath=o.get("closed", False), overlay=True)
        elif o["op"] == "circle":
            page.draw_circle(Pt(o["c"]), o["r"], color=o["color"], fill=fill, width=o["width"], overlay=True)

