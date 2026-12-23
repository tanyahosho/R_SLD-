"""Read an SLD from a CAD-exported PDF without AI: take the PDF's real text and its positions,
then use rules to turn the labels into SLD JSON.

Works on PDFs exported from AutoCAD / other CAD tools (the text is real text). A scanned PDF or
a photo has no text, so read() returns None and the caller can fall back to AI.

How a drawing is read (label style of the reference SLDs, reference_sld/*.png):
- Words -> lines -> "labels" (lines stacked under each other, left aligned), for example
  "63AF/ 63AT TPN MCCB" or "630A HD COPPER BUSBARS AT ...".
- A label with a breaker type AND a rating is a breaker. Legend tables have no ratings, so they
  are not counted.
- The biggest breaker (ACB first) is the incomer, a label with COUPLER is the bus coupler, a
  label with kW is a motor, everything else is an outgoing feeder.
- Extras (ZCT/ELR, DM/EMS, IDMTL relays, L1 L2 L3 lamps, surge arrester) and load names are
  matched to the breaker of their column.
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

import registry
from schema import SLD, enum_values, options

log = logging.getLogger("reverse_sld")

MIN_TEXT_CHARS = 20          # fewer characters than this = scanned / image PDF
MAX_PAGES = 60               # a full SLD set; later pages are listed in a note
MAX_DEVICES = 24             # options.yaml limits.max_devices_per_section

# ------------------------------------------------------------------ patterns

# Breaker / meter / relay names come from config/components.yaml (registry.py, drawing=True).
AF_RE = re.compile(r"(\d{1,4})\s*AF(?![A-Z])")
AT_RE = re.compile(r"(\d{1,4})\s*AT(?![A-Z])")
AMP_RE = re.compile(r"(?<![/\d.])(\d{1,4})\s*A(?:MP|MPS)?\b")
CT_RE = re.compile(r"(?:\d\s*X\s*)?(\d{2,5})\s*/\s*([15])\s*A")
KW_RE = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*KW\b")
# Panel info under each panel name: "I.C = 36kA  C.L = 308kW  M.D = 150kW" (one per panel)
PANEL_INFO_RE = re.compile(r"\bC\s*\.?\s*L\s*\.?\s*=|\bM\s*\.?\s*D\s*\.?\s*=|\bI\s*\.?\s*C\s*\.?\s*=")
MAX_PANELS = 150             # boards per file (one A0 sheet can hold 16 or more, a set many more)
COUPLER_RE = re.compile(r"\bCOUPLER\b|\bB\s*/\s*C\b|\bBUS\s*SECTION")
BUSBAR_RE = re.compile(r"\bBUS\s*-?\s*BAR")  # no end \b: OCR may glue "BUSBARSAT"
POLES = [  # longest first
    (re.compile(r"\bTPN\b|\bFP\b|\b4\s*P(?:OLE)?\b"), 4),
    (re.compile(r"\bTP\b|\b3\s*P(?:OLE)?\b"), 3),
    (re.compile(r"\bDP\b|\b2\s*P(?:OLE)?\b"), 2),
    (re.compile(r"\bSPN\b|\bSP\b|\b1\s*P(?:OLE)?\b"), 1),
]
STAR_DELTA_RE = re.compile(r"STAR\s*-?\s*DELTA|\bS\s*[/-]\s*D\b|\bY\s*[/-]\s*D\b|\bSDS\b|\bASD\b")
DOL_RE = re.compile(r"\bDOL\b")

# Extras near a breaker: config/components.yaml drawing_tags (ELR, METERING, PROTECTION, LAMPS, AV, SPD)
FEEDER_TAGS = ("ELR", "METERING", "PROTECTION", "LAMPS")

LOAD_WORDS = re.compile(
    r"^TO\b|\b(LIGHT\w*|PUMP\w*|LIFT\w*|UPS|SPARE|AHU|FANS?|CHILLER\w*|HVAC|PLUG\w*|SOCKET\w*|POWER|"
    r"PANEL|FEEDER|DB\w*|LDB\w*|PDB\w*|MLDB\w*|SMDB\w*|EMDB\w*|SB\w*|MSB\w*|MCC\w*|APFC|CAPACITOR\w*|"
    r"HEATER\w*|COMPRESSOR\w*|BLOWER\w*|CONVEYOR\w*|AC|VRV|VRF|LIFT\w*)\b")
NOT_LOAD = re.compile(r"\bCT\b|\bCL\s*\d|\bVA\b|BUS\s*-?\s*BAR|BUSDUCT|\bKA\b|CURRENT DENSITY|SQMM")

DRAWING_NO_RE = re.compile(r"(?:DRAWING|DWG)\.?\s*(?:NO|NUMBER)\.?\s*[:.\-]?\s*([A-Z0-9][A-Z0-9\-/_.]{2,})")
TITLE_RE = re.compile(r"\b(?:PROJECT|TITLE)\s*(?:NAME)?\s*[:\-]\s*(.{3,60})")


class PdfReadError(ValueError):
    """User-facing problem with the PDF itself (broken / password protected)."""


class NoSldText(ValueError):
    """The PDF opened but its text cannot give an SLD. `reason`: 'image' (no text, a scan or an image
    export), 'garbled' (fonts without a text map), 'no_devices' (text, but no breakers found)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


# ------------------------------------------------------------------ text geometry

@dataclass
class Line:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float


@dataclass
class Label:
    """Lines stacked under each other (one CAD text block)."""
    lines: list[Line]
    page: int

    @property
    def text(self) -> str:
        return " ".join(ln.text for ln in self.lines).upper()

    @property
    def x0(self) -> float:
        return min(ln.x0 for ln in self.lines)

    @property
    def xc(self) -> float:
        return (self.x0 + max(ln.x1 for ln in self.lines)) / 2

    @property
    def top(self) -> float:
        return self.lines[0].top

    @property
    def bottom(self) -> float:
        return self.lines[-1].bottom

    @property
    def yc(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def size(self) -> float:
        return max(ln.size for ln in self.lines)


def _words(chars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build words from upright characters by position only.

    CAD exports often write each glyph separately and in any order (even right to left), which
    makes pdfplumber's own word builder split "63AF/" into "63", "A", "F", "/". Here characters on
    the same row are sorted by x and joined while they touch; a space or a gap starts a new word."""
    rows: list[list[dict[str, Any]]] = []
    for c in sorted((c for c in chars if c.get("upright", True)), key=lambda c: (round(c["top"], 1), c["x0"])):
        size = max(c.get("size") or (c["bottom"] - c["top"]), 1.0)
        if rows and abs(c["top"] - rows[-1][0]["top"]) <= 0.3 * size and abs(
                (c.get("size") or 0) - (rows[-1][0].get("size") or 0)) <= 0.25 * size:
            rows[-1].append(c)
        else:
            rows.append([c])
    words: list[dict[str, Any]] = []
    for row in rows:
        row.sort(key=lambda c: c["x0"])
        cur: list[dict[str, Any]] = []
        for c in row:
            size = max(c.get("size") or (c["bottom"] - c["top"]), 1.0)
            if c["text"].isspace():
                if cur:
                    words.append(_word(cur))
                cur = []
                continue
            if cur and c["x0"] - cur[-1]["x1"] > 0.15 * size:
                words.append(_word(cur))
                cur = []
            cur.append(c)
        if cur:
            words.append(_word(cur))
    return words


def _word(chars: list[dict[str, Any]]) -> dict[str, Any]:
    return {"text": "".join(c["text"] for c in chars), "x0": min(c["x0"] for c in chars),
            "x1": max(c["x1"] for c in chars), "top": min(c["top"] for c in chars),
            "bottom": max(c["bottom"] for c in chars), "size": max(c.get("size") or 0 for c in chars)}


def _lines(words: list[dict[str, Any]]) -> list[Line]:
    """Words on one row, close together -> one line. Far apart (another feeder column) -> new line."""
    out: list[Line] = []
    rows: list[list[dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        size = max(w.get("size") or (w["bottom"] - w["top"]), 1.0)
        if rows and abs(w["top"] - rows[-1][0]["top"]) <= 0.4 * size:
            rows[-1].append(w)
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w["x0"])
        cur = [row[0]]
        for w in row[1:]:
            size = max(w.get("size") or (w["bottom"] - w["top"]), 1.0)
            if w["x0"] - cur[-1]["x1"] > 1.5 * size:
                out.append(_line(cur))
                cur = [w]
            else:
                cur.append(w)
        out.append(_line(cur))
    return out


def _line(words: list[dict[str, Any]]) -> Line:
    return Line(" ".join(w["text"] for w in words), min(w["x0"] for w in words), max(w["x1"] for w in words),
                min(w["top"] for w in words), max(w["bottom"] for w in words),
                max(w.get("size") or (w["bottom"] - w["top"]) for w in words))


def _labels(lines: list[Line], page: int, max_gap: float = 0.8) -> list[Label]:
    """Stack left-aligned lines that sit right under each other."""
    labels: list[Label] = []
    open_: list[Label] = []  # labels whose last line is close enough above to still grow
    for ln in sorted(lines, key=lambda ln: (ln.top, ln.x0)):
        open_ = [lab for lab in open_ if ln.top - lab.lines[-1].bottom <= max_gap * ln.size + 1]
        best = None
        for lab in open_:
            last = lab.lines[-1]
            gap = ln.top - last.bottom
            if -(0.6 if max_gap > 1 else 0.2) * ln.size <= gap <= max_gap * ln.size and abs(ln.x0 - last.x0) <= 1.5 * ln.size \
                    and abs(ln.size - last.size) <= 0.35 * max(ln.size, last.size):
                if best is None or abs(ln.x0 - last.x0) < abs(ln.x0 - best.lines[-1].x0):
                    best = lab
        if best is None:
            best = Label([ln], page)
            labels.append(best)
            open_.append(best)
        else:
            best.lines.append(ln)
    return labels


# ------------------------------------------------------------------ parsed parts

@dataclass
class Breaker:
    label: Label
    kind: str
    rating: int
    trip: int | None
    poles: int
    coupler: bool
    extras: set[str] = field(default_factory=set)
    load: str = ""
    load_type: str = "LOAD"


@dataclass
class Motor:
    label: Label
    kw: float
    starter: str
    name: str


def _poles(text: str, default: int = 4) -> int:
    for rx, n in POLES:
        if rx.search(text):
            return n
    return default


def _breaker(lab: Label) -> Breaker | None:
    text = lab.text
    kind = registry.breaker_type(text, drawing=True)
    if not kind:
        return None
    af, at = AF_RE.search(text), AT_RE.search(text)
    if af:
        rating = int(af.group(1))
    elif at:
        rating = int(at.group(1))
    else:
        plain = AMP_RE.search(CT_RE.sub(" ", text))
        if not plain:
            return None  # a breaker name with no rating: legend text, not a drawn breaker
        rating = int(plain.group(1))
    if rating <= 0:
        return None
    trip = int(at.group(1)) if at else None
    return Breaker(lab, kind, rating, trip if trip != rating else None, _poles(text),
                   bool(COUPLER_RE.search(text)))


def _looks_like_unknown_device(text: str) -> bool:
    """A rated device label ('63A TPN XYZ') that no component in components.yaml names."""
    if registry.find(text, drawing=False) or registry.find(text, drawing=True):
        return False  # known (or skipped on purpose, like a local 'ISOL')
    if BUSBAR_RE.search(text) or "BUSDUCT" in text or KW_RE.search(text) or len(text) > 60:
        return False
    rated = AF_RE.search(text) or AMP_RE.search(CT_RE.sub(" ", text))
    return bool(rated) and any(rx.search(text) for rx, _ in POLES)


def _motor(lab: Label) -> Motor | None:
    text = lab.text
    m = KW_RE.search(text)
    # "C.L = 308kW" / "M.D = 150kW" are panel loads, not motors
    if not m or "=" in text or PANEL_INFO_RE.search(text) or re.search(r"DEMAND|CONNECTED|\bLOAD\b", text):
        return None
    if float(m.group(1)) > 500:
        return None
    starter = "STAR_DELTA" if STAR_DELTA_RE.search(text) else "DOL" if DOL_RE.search(text) else "AUTO"
    name = KW_RE.sub(" ", text)
    name = STAR_DELTA_RE.sub(" ", DOL_RE.sub(" ", name))
    name = re.sub(r"\b(MOTOR|STARTER|FEEDER|TO)\b", " ", name)
    name = _clean_name(name) or "Motor"
    return Motor(lab, float(m.group(1)), starter, name)


def _clean_name(text: str) -> str:
    text = re.sub(r"^\s*TO\s+", "", text.strip())
    text = re.sub(r"\s+", " ", text).strip(" -:,.")
    if not re.search(r"[A-Z]", text):
        return ""
    return text[:40]  # CAD text is upper case: keep it as drawn


def _load_type(text: str) -> str:
    if re.search(r"\bMCC\w*", text):
        return "MCC"
    if re.search(r"\b(SB|SBE|MSB|LSB|LSBE|SMSB)\b", text):
        return "SB"
    if re.search(r"\b(DB|DBE|LDB|LDBE|PDB|MLDB|SMDB|EMDB)\b", text) or re.search(r"\bDB\s*-", text):
        return "DB"
    return "LOAD"


# ------------------------------------------------------------------ matching parts to breakers

def _owner(lab: Label, breakers: list[Breaker], incomers: set[int], dy_max: float,
           both_sides: bool = False, left_edge: bool = False) -> Breaker | None:
    """Breaker of the column this extra sits in: extras sit left of their breaker's label
    (a surge arrester may also sit right of the line, so `both_sides`). left_edge: measure from the
    label's left edge, not its centre (a user component's "63A SDU" starts at the line and runs right)."""
    best, best_d = None, 0.0
    for b in breakers:
        if b.label.page != lab.page:
            continue
        size = b.label.size
        reach = (20 if id(b) in incomers else 10) * size
        dx = b.label.x0 - (lab.x0 if left_edge else lab.xc)
        if both_sides and dx < 0:
            dx = lab.x0 - b.label.x0  # text to the right: measure from its left edge
        dy = abs(b.label.yc - lab.yc)
        if -1.5 * size <= dx <= reach and dy <= dy_max * size:
            d = dx + 0.3 * dy
            if best is None or d < best_d:
                best, best_d = b, d
    return best


def _nearest_in_column(lab: Label, breakers: list[Breaker], max_dx: float) -> Breaker | None:
    best, best_d = None, 0.0
    for b in breakers:
        if b.label.page != lab.page:
            continue
        dx = abs(b.label.x0 - lab.x0)
        dy = abs(b.label.yc - lab.yc)
        if min(dx, abs(b.label.xc - lab.xc)) <= max_dx * b.label.size and dy <= 40 * b.label.size:
            d = dx + 0.2 * dy
            if best is None or d < best_d:
                best, best_d = b, d
    return best


def _pick_incomer(group: list[Breaker]) -> Breaker | None:
    cands = [b for b in group if not b.coupler]
    if not cands:
        return None
    acbs = [b for b in cands if b.kind == "ACB"]
    pool = acbs or cands
    top = max(b.rating for b in pool)
    return min((b for b in pool if b.rating == top), key=lambda b: (b.label.page, b.label.top, b.label.x0))


# ------------------------------------------------------------------ main

def _page_meta(pages: list[Any]) -> dict[str, str]:
    w, h = float(pages[0].width), float(pages[0].height)
    long_side = max(w, h)
    size = min({"A4": 842, "A3": 1191, "A2": 1684}.items(), key=lambda kv: abs(kv[1] - long_side))[0]
    return {"size": size, "orientation": "landscape" if w >= h else "portrait"}


def read(data: bytes, file_name: str) -> list[tuple[str, SLD, list[str], dict[str, float] | None]] | None:
    """PDF bytes -> one (panel name, SLD, notes) per panel drawn in it (panel name "" when the
    drawing has one panel). Raises NoSldText when the text cannot give an SLD (scan, image export,
    broken fonts, no breakers). None only if pdfplumber is not installed."""
    try:
        import pdfplumber
    except ImportError:  # dependency missing: let the caller use AI instead
        log.warning("pdfplumber is not installed; PDF text reading is off")
        return None
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:  # broken or encrypted file
        raise PdfReadError("The PDF could not be opened. It may be damaged or password protected.") from exc

    pages_words: list[list[dict[str, Any]]] = []
    try:
        with pdf:
            n_all = len(pdf.pages)
            pages = pdf.pages[:MAX_PAGES]
            if not pages:
                raise NoSldText("image", "The PDF has no pages.")
            page_meta = _page_meta(pages)
            page_meta["_sizes"] = [(float(p.bbox[0]), float(p.bbox[1]), float(p.width), float(p.height)) for p in pages]  # type: ignore[assignment]
            pages_words = [_words(page.chars) for page in pages]
    except NoSldText:
        raise
    except Exception as exc:  # pdfminer can fail on odd files
        raise PdfReadError("The PDF could not be read.") from exc
    text = "".join(w["text"] for ws in pages_words for w in ws).upper()
    if len(text) < MIN_TEXT_CHARS:
        raise NoSldText("image", "This PDF has no text, only a picture of the drawing (a scan or an image export).")
    if text.count("(CID:") * 7 > len(text) * 0.3:
        raise NoSldText("garbled", "The text in this PDF uses fonts that cannot be read as letters.")
    out = from_words(pages_words, page_meta, file_name)
    if n_all > MAX_PAGES:
        out[0][2].append(f"The PDF has {n_all} pages; only the first {MAX_PAGES} were read.")
    return out


def _region(group: list[Label], sizes: list[tuple[float, ...]]) -> dict[str, float] | None:
    """Where a panel sits in the drawing: its page (0-based) and its box as fractions of that page,
    with a margin, so the viewer can show just this panel."""
    if not group:
        return None
    pages = [lab.page for lab in group]
    page = max(set(pages), key=pages.count)
    if page >= len(sizes):
        return None
    ox, oy, pw, ph = sizes[page] if len(sizes[page]) == 4 else (0.0, 0.0, *sizes[page])
    labs = [lab for lab in group if lab.page == page]
    # Keep to the columns the panel's breakers sit in, so the title block and notes beside the
    # last panel on a page are left out; risers and feeder names above the breakers stay in
    devs = [lab for lab in labs if _breaker(lab) or _motor(lab)]
    if devs:
        pad = 4 * max(lab.size for lab in devs)
        lo = min(lab.x0 for lab in devs) - pad
        hi = max(max(ln.x1 for ln in lab.lines) for lab in devs) + pad
        labs = [lab for lab in labs if lab.x0 >= lo and max(ln.x1 for ln in lab.lines) <= hi] or devs
    # Word positions are in the page box, which may not start at 0 (CAD exports)
    x0 = min(lab.x0 for lab in labs) - ox
    x1 = max(max(ln.x1 for ln in lab.lines) for lab in labs) - ox
    top = min(lab.top for lab in labs) - oy
    bottom = max(lab.bottom for lab in labs) - oy
    mx, my = 0.03 * pw, 0.04 * ph
    x0, x1 = max(0.0, x0 - mx), min(pw, x1 + mx)
    top, bottom = max(0.0, top - my), min(ph, bottom + my)
    if pw <= 0 or ph <= 0 or x1 <= x0 or bottom <= top:
        return None
    return {"page": page, "x": x0 / pw, "y": top / ph, "w": (x1 - x0) / pw, "h": (bottom - top) / ph}


def from_words(pages_words: list[list[dict[str, Any]]], page_meta: dict[str, Any],
               file_name: str, ocr: bool = False) -> list[tuple[str, SLD, list[str], dict[str, float] | None]]:
    """Positioned words per page (from PDF text or from OCR) -> one (panel, SLD, notes, region) per
    panel. Region = where the panel sits (page + box as page fractions), when page sizes are known.
    Raises NoSldText('no_devices') when no breakers are found."""
    page_meta = dict(page_meta)
    sizes: list[tuple[float, ...]] = page_meta.pop("_sizes", None) or []
    labels: list[Label] = []
    all_text: list[str] = []
    for i, words in enumerate(pages_words):
        if not words:
            continue
        lines = _lines(words)
        all_text.extend(ln.text.upper() for ln in lines)
        labels.extend(_labels(lines, i, 1.4 if ocr else 0.8))  # OCR boxes sit further apart
    dn = next((m for t in all_text if (m := DRAWING_NO_RE.search(t))), None)
    title = next((m for t in all_text if (m := TITLE_RE.search(t))), None)
    project = title.group(1).strip() if title else Path(file_name).stem[:60]
    drawing_no = dn.group(1) if dn else ""
    panels = _split_panels(labels)
    out: list[tuple[str, SLD, list[str], dict[str, float] | None]] = []
    for name, group in panels:
        got = _build(group, all_text, page_meta, f"{project} - {name}" if name else project, drawing_no)
        if got is not None:
            out.append((name, *got, _region(group, sizes)))
    if not out:
        raise NoSldText("no_devices", "The PDF has text, but no breakers with ratings were found in it "
                                      "(for example '63AF/63AT TPN MCCB').")
    if len(out) > MAX_PANELS:
        out = out[:MAX_PANELS]
        out[0][2].append(f"The PDF has more than {MAX_PANELS} panels; only the first {MAX_PANELS} were read.")
    return out


def _split_panels(labels: list[Label]) -> list[tuple[str, list[Label]]]:
    """One drawing can hold several panels side by side. Each panel has an info line
    ("I.C = 36kA C.L = 308kW M.D = 150kW") at its left edge, under its name. Everything from one
    info line to the next one on the right belongs to that panel. No info lines = one panel per page
    (or one panel for the whole PDF when only one page has breakers)."""
    anchors = [lab for lab in labels if PANEL_INFO_RE.search(lab.text) and not _breaker(lab)]
    by_page: dict[int, list[Label]] = {}
    for lab in labels:
        by_page.setdefault(lab.page, []).append(lab)
    groups: list[tuple[str, list[Label]]] = []
    for page, labs in sorted(by_page.items()):
        mine = sorted((a for a in anchors if a.page == page), key=lambda a: a.x0)
        if len(mine) < 2:
            name = _panel_name(mine[0], labs) if mine else ""
            groups.append((name, labs))
            continue
        for row_anchors, row_labs in _anchor_rows(mine, labs):
            buckets: list[list[Label]] = [[] for _ in row_anchors]
            for lab in row_labs:
                idx = 0
                for i, a in enumerate(row_anchors):
                    if lab.x0 >= a.x0 - 2 * a.size:
                        idx = i
                buckets[idx].append(lab)
            for a, bucket in zip(row_anchors, buckets):
                groups.append((_panel_name(a, labs) or f"Panel {len(groups) + 1}", bucket))
    # Pages that hold no breakers (legend, notes) are not panels; with several panels, a group
    # with only one breaker (a socket or isolator mentioned in the notes) is not a panel either
    counts = [(n, g, sum(1 for lab in g if _breaker(lab) or _motor(lab))) for n, g in groups]
    groups = [(n, g) for n, g, k in counts if k >= (2 if sum(1 for *_, k2 in counts if k2 >= 2) else 1)]
    if len(groups) > 1 and not any(n for n, _ in groups):
        # several pages but no panel names: number them
        groups = [(f"Page {g[0].page + 1}", g) for _, g in groups]
    if len(groups) == 1:
        return [("" if not groups[0][0] or groups[0][0].startswith("Page") else groups[0][0], groups[0][1])]
    return groups


def _anchor_rows(anchors: list[Label], labs: list[Label]) -> list[tuple[list[Label], list[Label]]]:
    """Boards drawn in several rows on one sheet: [(anchors of a row left to right, labels of that row)].
    Info lines at about the same height are one row (a board in a revision cloud may sit a little
    lower). The border between two rows is the widest empty band of text between them, so it works
    whether the name is written at the top or at the bottom of each board. One row: all labels."""
    if not anchors:
        return [([], labs)]
    span = (max(lab.bottom for lab in labs) - min(lab.top for lab in labs)) or 1.0
    rows: list[list[Label]] = []
    for a in sorted(anchors, key=lambda a: a.yc):
        if rows and a.yc - rows[-1][-1].yc <= 0.04 * span:
            rows[-1].append(a)
        else:
            rows.append([a])
    if len(rows) == 1:
        return [(sorted(rows[0], key=lambda a: a.x0), labs)]
    borders: list[float] = []
    for upper, lower in zip(rows, rows[1:]):
        lo, hi = max(a.bottom for a in upper), min(a.top for a in lower)
        inside = sorted((max(lab.top, lo), min(lab.bottom, hi)) for lab in labs
                        if lab.bottom > lo and lab.top < hi)
        best, cur = (lo, lo), lo        # widest gap between labels from lo to hi
        for t, b in inside:
            if t - cur > best[1] - best[0]:
                best = (cur, t)
            cur = max(cur, b)
        if hi - cur > best[1] - best[0]:
            best = (cur, hi)
        borders.append((best[0] + best[1]) / 2)
    out: list[tuple[list[Label], list[Label]]] = [(sorted(r, key=lambda a: a.x0), []) for r in rows]
    for lab in labs:
        out[sum(1 for y in borders if lab.yc > y)][1].append(lab)
    return out


def _panel_name(anchor: Label, labs: list[Label]) -> str:
    """Panel name: text before 'I.C =' on the info line, or the label just above it."""
    before = re.split(r"\bI\s*\.?\s*C\s*\.?\s*=", anchor.text)[0].strip()
    if before and "=" not in before:
        return before[:40]
    best = None
    for lab in labs:
        if lab is anchor or "=" in lab.text:
            continue
        gap = anchor.top - lab.bottom
        if -0.2 * anchor.size <= gap <= 2 * anchor.size and abs(lab.x0 - anchor.x0) <= 3 * anchor.size:
            if best is None or gap < anchor.top - best.bottom:
                best = lab
    return best.lines[-1].text.strip()[:40] if best else ""


def _build(labels: list[Label], all_text: list[str], page_meta: dict[str, str],
           project: str, drawing_no: str) -> tuple[SLD, list[str]] | None:
    notes: list[str] = []
    motors = [m for lab in labels if (m := _motor(lab))]
    breakers = [b for lab in labels if (b := _breaker(lab))]
    if not breakers and not motors:
        return None

    # A breaker in the same column as a motor label is that motor's breaker, not a feeder
    motor_breakers: set[int] = set()
    for m in motors:
        own = next((b for b in breakers if b.label is m.label), None)  # "15KW DOL 32A MCCB" in one label
        if own is None:
            own = _nearest_in_column(m.label, [b for b in breakers if id(b) not in motor_breakers], 8)
        if own is not None:
            motor_breakers.add(id(own))
    devices = [b for b in breakers if id(b) not in motor_breakers]

    # Busbar sections: split at the bus coupler (same page), else one busbar
    coupler = next((b for b in devices if b.coupler), None)
    sides: list[list[Breaker]] = [devices]
    if coupler is not None:
        left = [b for b in devices if b is not coupler and (b.label.page != coupler.label.page
                                                            or b.label.x0 < coupler.label.x0)]
        right = [b for b in devices if b is not coupler and b.label.page == coupler.label.page
                 and b.label.x0 >= coupler.label.x0]
        if _pick_incomer(left) and _pick_incomer(right):
            sides = [left, right]
        else:
            notes.append("A bus coupler was found but not two Incoming breakers, so it is read as one busbar.")
            coupler.coupler = False
            coupler = None
    incomers = [inc for side in sides if (inc := _pick_incomer(side))]
    inc_ids = {id(b) for b in incomers}
    feeders = [b for side in sides for b in side if id(b) not in inc_ids and not b.coupler]

    # Extras and load names belong to the breaker of their column
    unrecognized: list[str] = []
    for lab in labels:
        text = lab.text
        if _breaker(lab) or KW_RE.search(text):
            continue
        if _looks_like_unknown_device(text) and text not in unrecognized:
            unrecognized.append(text)
        reg = registry.get()
        user = set(reg.user_extras_in(text, drawing=True))
        tags = {k for k in FEEDER_TAGS if reg.drawing_tag(text, k)} | user
        av = reg.drawing_tag(text, "AV")
        spd = reg.drawing_tag(text, "SPD")
        if tags or av or spd:
            owner = _owner(lab, incomers + feeders, inc_ids, 35, both_sides=spd and not (tags or av),
                           left_edge=bool(user) and tags == user and not (av or spd))
            if owner is not None:
                owner.extras |= tags
                if av:
                    owner.extras.add("AV")
                if spd:
                    owner.extras.add("SPD")
            continue
        if LOAD_WORDS.search(text) and not NOT_LOAD.search(text) and len(text) <= 60:
            owner = _nearest_in_column(lab, feeders, 4)
            if owner is not None and not owner.load:
                owner.load = "Spare" if "SPARE" in text else _clean_name(text)
                owner.load_type = _load_type(text)

    # Busbar ratings and material from "630A HD COPPER BUSBARS" style text
    bus_labels = [lab for lab in labels if BUSBAR_RE.search(lab.text) and "BUSDUCT" not in lab.text]
    joined = " ".join(all_text)
    material = "AL" if re.search(r"\bALUMINI?UM\b|\bAL\b\s+BUS", joined) else "CU"
    neutral = "FULL" if re.search(r"FULL\s+(SIZE\s+)?NEUTRAL|100\s*%\s*NEUTRAL", joined) else "HALF"

    def bus_rating(side_breakers: list[Breaker], inc: Breaker | None) -> int:
        cands = []
        for lab in bus_labels:
            m = AMP_RE.search(CT_RE.sub(" ", lab.text))
            if m and int(m.group(1)) > 0:
                cands.append((lab, int(m.group(1))))
        if cands and side_breakers:
            ref = inc.label if inc else side_breakers[0].label
            same = [c for c in cands if c[0].page == ref.page] or cands
            return min(same, key=lambda c: abs(c[0].xc - ref.xc) + abs(c[0].yc - ref.yc))[1]
        if cands:
            return cands[0][1]
        return inc.rating if inc else max((b.rating for b in side_breakers), default=100)

    bus_ids = ["BS1", "BS2"][: len(sides)]
    busbars = [{"id": bid, "rating_a": bus_rating(side, _pick_incomer(side)), "material": material,
                "neutral": neutral} for bid, side in zip(bus_ids, sides)]
    if not bus_labels:
        notes.append("No busbar text was found, so the busbar rating is taken from the Incoming.")

    # CT ratio for each incomer: the CT text nearest to it, preferring one that matches its rating
    def incomer_ct(inc: Breaker) -> str:
        found = []
        for lab in labels:
            if lab.page != inc.label.page:
                continue
            for m in CT_RE.finditer(lab.text):
                d = abs(lab.xc - inc.label.xc) + abs(lab.yc - inc.label.yc)
                if d <= 40 * inc.label.size:
                    found.append((int(m.group(1)) != inc.rating, d, f"{m.group(1)}/{m.group(2)}A"))
        return min(found)[2] if found else ""

    sections: list[dict[str, Any]] = []

    def sec_id() -> str:
        return f"S{len(sections) + 1}"

    feeder_types = enum_values("feeder_types")
    incomer_breakers = enum_values("incomer_breakers")
    for inc, bid, side in zip(incomers, bus_ids, sides):
        e = inc.extras
        kind = inc.kind if inc.kind in incomer_breakers else ("MCCB" if inc.kind in feeder_types else inc.kind)
        sections.append({"id": sec_id(), "type": "INCOMER", "name": "Main Incoming" if len(incomers) == 1
                         else f"Incoming {bid}", "busbar_section": bid,
                         "params": {"breaker": kind, "rating_a": inc.rating, "trip_a": inc.trip, "poles": inc.poles,
                                    "ct_ratio": incomer_ct(inc), "mfm": "METERING" in e, "av_meters": "AV" in e,
                                    "lamps": "LAMPS" in e, "spd": "SPD" in e, "protection": "PROTECTION" in e,
                                    "extras": sorted(e & set(registry.get().user_extras))}})
    if coupler is not None:
        sections.append({"id": sec_id(), "type": "BUS_COUPLER", "name": "Bus Coupler", "busbar_section": "BS1",
                         "params": {"breaker": "ACB" if coupler.kind == "ACB" else "MCCB", "rating_a": coupler.rating,
                                    "trip_a": coupler.trip, "poles": coupler.poles}})

    n_feeder = 0
    for bid, side in zip(bus_ids, sides):
        side_ids = {id(b) for b in side}
        mine = sorted((b for b in feeders if id(b) in side_ids), key=lambda b: (b.label.page, b.label.x0, b.label.top))
        for start in range(0, len(mine), MAX_DEVICES):
            chunk = []
            for b in mine[start:start + MAX_DEVICES]:
                n_feeder += 1
                chunk.append({"id": f"F{n_feeder}", "type": b.kind, "rating_a": b.rating, "trip_a": b.trip,
                              "poles": b.poles, "load_name": b.load or "Load", "load_type": b.load_type,
                              "extras": sorted(b.extras & {*FEEDER_TAGS, *registry.get().user_extras})})
            name = "Outgoing Feeders" if len(sides) == 1 else f"Feeders {bid}"
            if start:
                name += f" ({start // MAX_DEVICES + 1})"
            sections.append({"id": sec_id(), "type": "OUTGOING", "name": name, "busbar_section": bid,
                             "feeders": chunk})

    for start in range(0, len(motors), MAX_DEVICES):
        chunk = [{"id": f"M{start + i + 1}", "kw": m.kw, "starter": m.starter, "load_name": m.name}
                 for i, m in enumerate(motors[start:start + MAX_DEVICES])]
        sections.append({"id": sec_id(), "type": "MOTOR_FEEDER", "name": "Motor Feeders", "busbar_section": "BS1",
                         "motors": chunk})
    sections.append({"id": sec_id(), "type": "OTHER", "name": "Other", "busbar_section": "BS1", "params": {}})

    if not incomers:
        notes.append("No Incoming was found in the PDF text.")
    unknown = sorted({b.kind for b in feeders if b.kind not in feeder_types})
    if unknown:
        notes.append(f"Breaker types not in the app's list were kept as typed: {', '.join(unknown)}.")
    if unrecognized:
        # never guessed into the SLD or the BOM: shown for checking and kept in logs/unrecognized.jsonl
        shown = ", ".join(f"“{t[:40]}”" for t in unrecognized[:8])
        more = f" and {len(unrecognized) - 8} more" if len(unrecognized) > 8 else ""
        notes.append(f"Not recognized (not drawn, add to config/components.yaml if needed): {shown}{more}.")
        for t in unrecognized:
            registry.log_unrecognized("drawing", t)

    sld_dict = {
        "project": {"name": project[:80], "drawing_no": drawing_no},
        "page": page_meta,
        "supply": _supply(joined),
        "busbar_sections": busbars,
        "sections": sections,
    }
    try:
        sld = SLD.model_validate(sld_dict)
    except ValidationError as e:
        log.warning("PDF text gave an invalid SLD: %s", e)
        return None
    notes.insert(0, f"Read from the PDF text: {len(incomers)} Incoming, {len(feeders)} feeder(s), "
                    f"{len(motors)} motor(s){', 1 bus coupler' if coupler else ''}.")
    return sld, notes


def _supply(text: str) -> dict[str, str]:
    if re.search(r"FROM\s+(DG|D\.G\.|GENERATOR)|\bDG\s+INCOMER", text):
        source = "GENERATOR"
    elif re.search(r"\bLT\s+SUPPLY\b|FROM\s+LT\b", text):
        source = "LT_SUPPLY"
    else:
        source = "TRANSFORMER"
    voltage = "230V_1PH" if re.search(r"230\s*V[^0-9]{0,20}(1\s*PH|SINGLE)", text) else "415V_3PH"
    if voltage not in [o["value"] for o in options()["voltages"]]:
        voltage = "415V_3PH"
    return {"source": source, "voltage": voltage}
