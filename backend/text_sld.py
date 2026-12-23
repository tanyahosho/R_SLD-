"""Make an SLD from plain text, without AI: a detailed prompt or an Excel BOM / inventory list.

Free and offline: plain Python rules (re) + openpyxl for Excel. No API key, no usage limit.

Both inputs become a list of *item lines* ("2 Nos 630AF / 630AT TPN MCCB", "ZCT", "DM",
"2500A HD Copper Busbar" ...), which are read the same way:

  * a line with a breaker type AND a rating is a breaker (incomer, bus coupler or feeder);
  * a line with kW + starter / pump / motor is a motor feeder;
  * CTs, meters, relays, ZCT / ELR, lamps and surge arresters belong to the breaker listed
    just above them (the order of a consultant BOM: breaker, then its accessories), or to the
    breaker they are written with in a prompt ("250A MCCB with ELR and DM");
  * busbar, busduct and enclosure lines set the panel-level parts;
  * the breaker marked incomer / main / I/C is the incomer; if none is marked, the first and
    biggest breaker is (consultant BOMs list the incomer first).

Everything that is read is reported back (read_as) and anything that is not drawn is listed
(notes), so the user can check the result.
"""
from __future__ import annotations

import copy
import io
import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import registry
from schema import INCOMER_PARTS, MAX_LAMP_SETS, SLD, options

# ------------------------------------------------------------------ patterns (text is upper-cased first)
# Component names (breakers, meters, relays, CTs, lamps, SPD, ATS) are in config/components.yaml
# and are matched through registry.py. Only values (ratings, poles, quantities) and roles are here.

AF_RE = re.compile(r"(\d{1,4})\s*AF\b")
AT_RE = re.compile(r"(\d{1,4})\s*AT\b")
AMP_RE = re.compile(r"(?<![/\d.\-])(\d{1,4})\s*(?:A|AMPS?|AMPERES?)\b(?!\s*/)")
CT_RE = re.compile(r"(?:(\d)\s*[X×]\s*)?(\d{2,5})\s*/\s*([15])\s*A\b")
KW_RE = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*(KW|HP)\b")
KA_RE = re.compile(r"(\d{1,3})\s*KA\b")
POLES = [
    (re.compile(r"\bTPN\b|\bFP\b|\b4\s*-?\s*P(?:OLES?)?\b|\bFOUR\s+POLE"), 4),
    (re.compile(r"\bTP\b|\b3\s*-?\s*P(?:OLES?)?\b|\bTRIPLE\s+POLE"), 3),
    (re.compile(r"\bDP\b|\b2\s*-?\s*P(?:OLES?)?\b|\bDOUBLE\s+POLE"), 2),
    (re.compile(r"\bSPN\b|\bSP\b|\b1\s*-?\s*P(?:OLES?)?\b|\bSINGLE\s+POLE"), 1),
]
STAR_DELTA_RE = re.compile(r"STAR\s*-?\s*DELTA|\bS\s*[/-]\s*D\b|\bY\s*[/-]\s*(?:D|Δ)\b|\bSDS\b|\bASD\b")
DOL_RE = re.compile(r"\bDOL\b|DIRECT\s+ON\s+LINE")
MOTOR_RE = re.compile(r"\bMOTORS?\b|\bPUMPS?\b|\bSTARTERS?\b|\bFANS?\b|\bBLOWERS?\b|\bCOMPRESSORS?\b|\bAHU\b|\bDOL\b|STAR")

ROLE_INCOMER = re.compile(r"\bINCOM\w*|\bI\s*/\s*C\b|\bMAIN\s+(?:BREAKER|SWITCH|ACB|MCCB|INCOMER)|\bMAINS?\b(?!\s*BUS)")
ROLE_COUPLER = re.compile(r"\bCOUPLER\b|\bB\s*/\s*C\b|\bBUS\s*SECTION\w*|\bBUS\s*TIE\b")
SPARE_RE = re.compile(r"\bSPARES?\b")

BUSBAR_RE = re.compile(r"BUS\s*-?\s*BARS?\b|\bBB\b")
BUSDUCT_RE = re.compile(r"BUS\s*-?\s*DUCTS?|BUS\s*-?\s*WAY|\bBUS\s*TRUNK")
ENCLOSURE_RE = re.compile(r"\bCOSMOS\b|COLUMNAR|ENCLOSURE|CUBICLE|SWITCHBOARD|\bPANEL\s+BOARD|\bKIOSK\b")
WP_RE = re.compile(r"WEATHER\s*-?\s*PROOF|\bWP\b|OUTDOOR|\bIP\s*6[56]\b")
COPPER_RE = re.compile(r"\bCOPPER\b|\bCU\b")
ALU_RE = re.compile(r"\bALUMIN\w*\b|\bAL\b")

# load / destination words
LOAD_WORDS = re.compile(
    r"\b(LIGHT\w*|PUMP\w*|LIFTS?|ELEVATORS?|ESCALATORS?|UPS|AHU|FCU|FANS?|CHILLERS?|HVAC|VRF|VRV|AC|A/C|"
    r"PLUGS?|SOCKETS?|POWER|HEATERS?|COMPRESSORS?|BLOWERS?|CONVEYORS?|APFC|CAPACITOR\w*|CHARGERS?|EV|"
    r"KITCHEN|LAUNDRY|SIGNAGE|STREET\s+LIGHT\w*|FIRE\s+\w+|SPRINKLER\w*|JOCKEY|HYDRANT|BMS|"
    r"[A-Z]*DB[\w\-]*|[A-Z]*SB[\w\-]*|MCC[\w\-]*|MSB[\w\-]*|SMDB[\w\-]*|EMSB[\w\-]*)\b")
FOR_RE = re.compile(r"\b(?:FOR|TO|FEEDING|SUPPLYING|SUPPLY\s+TO|LOAD)\s*[:\-]?\s+(?:THE\s+)?([A-Z0-9][A-Z0-9 &/\-.#]{0,40})")

WORD_NUM = {w: i for i, w in enumerate(
    "ZERO ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN FIFTEEN SIXTEEN "
    "SEVENTEEN EIGHTEEN NINETEEN TWENTY".split())}
QTY_RE = [
    re.compile(r"\bQTY\s*[:=.]?\s*(\d{1,3})\b"),
    re.compile(r"(?<![\d./])(\d{1,3})\s*(?:NOS?\b\.?|NUMBERS?\b|NO\.|SETS?\b|PCS\b|PIECES?\b|UNITS?\b|[X×](?=\s|\d|[A-Z]))"),
    re.compile(r"^\(?(\d{1,3})\)?\s+(?=[A-Z(])(?!(?:A|AF|AT|AMPS?|P|POLES?|KW|HP|KVA|V|KA|MM|SQ)\b)"),
    # quantity written after the item: "200A MCCB x3", "63A MCB × 2 for lights" (not busbar sizes like 2x100x10)
    re.compile(r"(?:^|\s)[X×]\s*(\d{1,3})(?=\s*$|\s*[,;)]|\s+(?:NOS?\b|FOR\b|TO\b|WITH\b|SPARE))"),
]
UNIT_QTY = re.compile(r"^\s*(\d{1,4})(?:\.0+)?\s*(?:NOS?\.?|NUMBERS?|SETS?|PCS|PIECES?|UNITS?|EA|EACH|LOTS?)?\s*$", re.I)

STD_BUSBAR = [100, 160, 200, 250, 400, 630, 800, 1000, 1250, 1600, 2000, 2500, 3200, 4000, 5000, 6300]
PAGES = ["A3", "A2", "A1", "A0"]


class TextSldError(ValueError):
    """Message is shown to the user."""


# ------------------------------------------------------------------ one item line

@dataclass
class Item:
    text: str
    qty: int = 1
    kind: str = "unknown"   # breaker motor ct zct elr relay meter ammeter voltmeter selector lamp spd busbar busduct
    #                         enclosure ats note
    btype: str = ""
    af: int = 0
    at: int = 0
    poles: int = 0
    role: str = ""          # incomer / coupler / feeder
    load: str = ""
    spare: bool = False
    kw: float = 0.0
    starter: str = "AUTO"
    ct: str = ""
    ct_class: str = ""      # metering / protection
    rating: int = 0         # busbar / busduct
    material: str = ""
    extras: set[str] = field(default_factory=set)       # inline "with ..." accessories
    user: set[str] = field(default_factory=set)         # user-added components (Add component) it names
    children: list["Item"] = field(default_factory=list)  # accessory lines listed under this breaker
    row: int = -1           # Excel: its row in the panel's rows (source.rows), to highlight it on the drawing
    purpose: str = ""       # a control fuse: what it feeds, "meter" (DM / meters) or "lamp", from its text or Feeder / Tag
    comp: str = ""          # kind "comp": the components.yaml id it is drawn as (its own symbol)
    edited: bool = False    # Excel: the user changed this row beside the drawing (its text wins over other rows')
    shown: str = ""         # an edited row the app cannot read: drawn as what it was, with this (the typed text) at it
    sets: list[int] = field(default_factory=list)   # Incoming lamps: the sets of L1 L2 L3 this row draws (from 1)
    old: "Item | None" = None   # Excel: an existing row the user edited -> the part it was (drawn over in place)
    name: str = ""          # Excel: its Item / Description cell alone (text adds the Specification cell)

    def acc(self) -> list["Item"]:
        return self.children


def _qty(text: str) -> tuple[int | None, str]:
    """Quantity written in a prompt clause, and the clause without it."""
    for rx in QTY_RE:
        m = rx.search(text)
        if m:
            n = int(m.group(1))
            if 0 < n <= 200:
                return n, (text[:m.start()] + " " + text[m.end():]).strip()
    m = re.match(r"^(?:A\s+|AN\s+)?(" + "|".join(WORD_NUM) + r")\b\s*(?:NOS?\.?|X|NUMBERS?\s+OF|OF)?\s*", text)
    if m and m.group(1) in WORD_NUM and WORD_NUM[m.group(1)] > 0:
        return WORD_NUM[m.group(1)], text[m.end():].strip()
    return None, text


def _poles(text: str) -> int:
    for rx, n in POLES:
        if rx.search(text):
            return n
    return 0


def _is(text: str, kind: str) -> bool:
    """Does the text name an accessory of this kind (config/components.yaml)?"""
    return registry.has_kind(text, kind)


def _accessory_kinds(text: str) -> set[str]:
    """Accessories mentioned in a text: 'with ZCT, ELR and DM' -> {elr, meter}."""
    out = set()
    if _is(text, "zct") or _is(text, "elr"):
        out.add("elr")
    for kind in ("meter", "relay", "lamp", "spd", "ammeter", "voltmeter", "selector"):
        if _is(text, kind):
            out.add(kind)
    if CT_RE.search(text) or _is(text, "ct"):
        out.add("ct")
    return out


def _load_name(text: str, original: str) -> str:
    """'4 nos 100A MCCB for lighting with ELR' -> 'Lighting'."""
    m = FOR_RE.search(text)
    if m:
        name = re.split(r"\b(?:WITH|C/W|COMPLETE|AND\s+\d|EACH|HAVING|USING|RATED|ON\s+PAGE)\b|[,;(]", m.group(1))[0]
        name = re.sub(r"\b(?:FEEDERS?|LOADS?|CIRCUITS?|THE|OUTGOINGS?|PANEL\s+FEEDERS?)\b", " ", name)
        name = re.sub(r"\s+", " ", name).strip(" -.&/")
        if name and not re.fullmatch(r"[\d\s.]+", name):
            return _title(name)
    m = re.search(r"\(([^)]{2,30})\)", original)
    if m and not re.search(r"\d+\s*/\s*\d|CL\s*\d|METER|PROTECT|CLASS|POLE", m.group(1).upper()):
        return _title(m.group(1))
    words = [w for w in LOAD_WORDS.findall(text) if w not in ("POWER",) or "POWER" == text.strip()]
    words = [w for w in words if not re.fullmatch(r"MCCB|MCB|ACB|RCCB|RCBO|ELCB|MPCB|DB|SB", w)]
    if words:
        return _title(" ".join(dict.fromkeys(words)))
    return ""


def _title(s: str) -> str:
    # board / feeder tags stay as written: "DB.L1.EXT.OGB-1", "SB-2", "DB.L1.M&E-1"
    keep_upper = re.compile(r"^(?:[A-Z]*DB[\w\-.&]*|[A-Z]*SB[\w\-.&]*|MCC[\w\-.&]*|UPS|AHU|FCU|HVAC|VRF|VRV|AC|A/C|EV|"
                            r"APFC|BMS|[A-Z0-9.&\-]*\d[A-Z0-9.&\-]*|L\d)$")
    return " ".join(w if keep_upper.match(w.upper()) else w.capitalize() for w in s.split())[:40]


def classify(text: str, qty: int | None = None) -> Item:
    """One BOM / prompt line -> Item."""
    original = text.strip()
    t = " " + re.sub(r"\s+", " ", original.upper().replace("–", "-").replace("—", "-")) + " "
    q, t_wo_qty = (qty, t) if qty is not None else _qty(t.strip())
    it = Item(text=original, qty=q or 1)
    t = " " + t_wo_qty + " "

    # what comes after "with / c/w" is accessories, not the main part
    sep = re.search(r"\bWITH\b|C/W|\bCOMPLETE\s+WITH\b|\bALONG\s+WITH\b|\bINCLUDING\b|\bHAVING\b|\bPLUS\b", t)
    main, rest = (t[:sep.start()], t[sep.end():]) if sep else (t, "")
    if rest:
        it.extras = _accessory_kinds(rest)
        it.user = set(registry.get().user_extras_in(rest))
        ct = CT_RE.search(rest)
        if ct:
            it.ct = f"{ct.group(2)}/{ct.group(3)}A"

    btype = registry.breaker_type(main)
    af = AF_RE.search(main)
    at = AT_RE.search(main)
    amp = None
    if not af:
        main_no_ct = CT_RE.sub(" ", main)
        main_no_ct = KA_RE.sub(" ", main_no_ct)
        amp = AMP_RE.search(main_no_ct)
    kw = KW_RE.search(t)
    rating = int(af.group(1)) if af else int(amp.group(1)) if amp else 0

    if ROLE_COUPLER.search(main):
        it.role = "coupler"
    elif ROLE_INCOMER.search(main):
        it.role = "incomer"
    it.spare = bool(SPARE_RE.search(t))

    # motor feeder: kW + starter / pump / motor words
    if kw and (MOTOR_RE.search(t) or STAR_DELTA_RE.search(t) or DOL_RE.search(t)) and not BUSBAR_RE.search(t):
        it.kind = "motor"
        it.kw = float(kw.group(1)) * (0.746 if kw.group(2) == "HP" else 1.0)
        it.kw = round(it.kw, 2)
        it.starter = "STAR_DELTA" if STAR_DELTA_RE.search(t) else "DOL" if DOL_RE.search(t) else "AUTO"
        it.load = _load_name(t, original) or ("Pump" if "PUMP" in t else "Motor")
        return it

    if BUSDUCT_RE.search(main):
        it.kind = "busduct"
        it.rating = rating
        return it
    if BUSBAR_RE.search(main) and not btype:
        it.kind = "busbar"
        it.rating = rating
        it.material = "AL" if ALU_RE.search(t) else "CU" if COPPER_RE.search(t) else ""
        return it

    if btype and rating and not re.search(r"SHUNT|AUX\w*|INTERLOCK|MOTOR\s+OPERAT|HANDLE|ACCESSOR|SPREADER|SHROUD", main):
        it.kind = "breaker"
        it.btype = btype
        it.af = rating
        it.at = int(at.group(1)) if at else rating
        it.poles = _poles(main)
        it.load = "Spare" if it.spare else _load_name(t, original)
        return it

    # a component the user added (drawn on / beside the feeder line): belongs to the breaker above it
    user = registry.get().user_extras_in(main)
    if user:
        it.kind = "user"
        it.user = set(user)
        return it
    # an accessory line: the first kind that matches, in this order
    for kind in ("ats", "zct", "elr"):
        if _is(main, kind):
            it.kind = kind
            return it
    ct = CT_RE.search(main)
    if ct and not _is(main, "ct") and (_is(main, "ammeter") or _is(main, "voltmeter")):
        it.ct = f"{ct.group(2)}/{ct.group(3)}A"     # "400/5A AMMETER c/w selector": the meter, read with its CT
        ct = None
    elif ct or _is(main, "ct"):
        it.kind = "ct"
        if ct:
            it.ct = f"{ct.group(2)}/{ct.group(3)}A"
        it.ct_class = "protection" if re.search(r"5P\d*|10P|PROTECT|\bPX\b", main) else "metering"
        return it
    if _is(main, "spd"):
        it.kind = "spd"
        return it
    if _is(main, "selector") and not _is(main, "meter"):
        it.kind = "selector"
        return it
    for kind in ("meter", "ammeter", "voltmeter", "relay", "lamp"):
        if _is(main, kind):
            it.kind = kind
            return it
    if ENCLOSURE_RE.search(main) or WP_RE.search(main):
        it.kind = "enclosure"
        return it
    it.kind = "note"   # not in components.yaml: reported as "Not drawn", never guessed
    return it


ACCESSORY = {"ct", "zct", "elr", "relay", "meter", "ammeter", "voltmeter", "selector", "lamp", "spd"}


# ------------------------------------------------------------------ prompt -> item lines

@dataclass
class Meta:
    name: str = ""
    drawing_no: str = ""
    page: str = "AUTO"
    orientation: str = "landscape"
    source: str = "TRANSFORMER"
    voltage: str = "415V_3PH"
    busbars: int = 1
    neutral: str = "HALF"
    # an Excel BOM: the Incoming draws only the meter / protection symbols its rows list (a prompt's
    # "with protection relays" keeps the whole set)
    strict: bool = False


def _meta(text: str) -> Meta:
    t = text.upper()
    m = Meta()
    pg = re.search(r"\b(A[0-4])\b(?:\s*(?:PAGE|SHEET|SIZE|PAPER))?", t)
    if pg and re.search(r"\b(?:PAGE|SHEET|SIZE|PAPER|DRAW\w*\s+ON|PRINT)\b", t[max(0, pg.start() - 25):pg.end() + 12]):
        m.page = pg.group(1)
    elif pg and pg.group(1) in ("A0", "A1", "A2", "A3", "A4") and not re.search(r"\d\s*A[0-4]\b", t):
        m.page = pg.group(1)
    if re.search(r"\bPORTRAIT\b", t):
        m.orientation = "portrait"
    if re.search(r"GENERATOR|\bDG\b|GEN\s*SET|GENSET", t):
        m.source = "GENERATOR"
    elif re.search(r"\bLT\s+SUPPLY\b|UTILITY|\bGRID\b|\bSP\s+POWER\b|\bEB\b|ELECTRICITY\s+BOARD", t):
        m.source = "LT_SUPPLY"
    if re.search(r"230\s*V|SINGLE\s*-?\s*PHASE|\b1\s*-?\s*PH(?:ASE)?\b", t):
        m.voltage = "230V_1PH"
    if re.search(r"FULL\s+NEUTRAL|100\s*%\s*NEUTRAL", t):
        m.neutral = "FULL"
    if re.search(r"\b(?:TWO|2)\s+(?:BUS\s*BAR|BUS|SECTION)S?\b|BUS\s+COUPLER|\bB\s*/\s*C\b|SPLIT\s+BUS", t):
        m.busbars = 2
    nm = re.search(r"(?:PROJECT|PANEL|BOARD|TITLE)\s*(?:NAME)?\s*(?:IS|=|:|-|CALLED|NAMED)\s*[\"“']?([A-Z0-9][\w\- ./&]{1,50}?)[\"”']?"
                   r"(?=\s*(?:,|;|\.|\n|$|\bWITH\b|\bHAVING\b|\bON\b))", t)
    if nm:
        m.name = _title(nm.group(1).strip())
    else:
        nm = re.search(r"\b([A-Z]*(?:MSB|SMSB|EMSB|MDB|SMDB|PDB|LDB|MLDB|DB|SB|MCC|PCC)[\w\-]*(?:\s*\d[\w\-]*)?)\s+(?:PANEL|BOARD|SLD)\b", t)
        if nm:
            m.name = nm.group(1).strip()
    dn = re.search(r"(?:DRAWING|DWG)\s*(?:NO|NUMBER)\.?\s*[:=\-]?\s*([A-Z0-9][A-Z0-9\-/_.]{2,})", t)
    if dn:
        m.drawing_no = dn.group(1)
    return m


_META_ONLY = re.compile(
    r"^\s*(?:ON\s+)?(?:AN?\s+)?(?:A[0-4]\s*(?:PAGE|SHEET|SIZE)?|PAGE\s*(?:SIZE)?\s*[:=]?\s*A[0-4]|LANDSCAPE|PORTRAIT|"
    r"(?:PROJECT|PANEL|BOARD|TITLE)\s*(?:NAME)?\s*(?:IS|=|:|-|CALLED|NAMED).*|(?:DRAWING|DWG)\s*NO.*|"
    r"415\s*V.*|230\s*V.*|(?:FROM\s+)?(?:A\s+)?(?:TRANSFORMER|GENERATOR|DG|LT\s+SUPPLY)\b.*|SUPPLY\s*(?:FROM|IS)?.*|"
    r"(?:MAKE|CREATE|GENERATE|DRAW|DESIGN|PREPARE|BUILD)\b.*\b(?:SLD|PANEL|DIAGRAM|DRAWING|BOARD)\s*(?:FOR\s+.*)?)\s*\.?\s*$")


def prompt_items(text: str) -> list[Item]:
    """Split a prompt into clauses and read each one. Accessory-only clauses join the breaker before them."""
    # "... with (a) bus coupler ..." / "... and 2 incomers" start a new item
    text = re.sub(r"\b(?:with|and|plus)\s+(?:a\s+|an\s+|one\s+|1\s+)?(?=(?:bus\s*-?\s*coupler|b\s*/\s*c\b|bus\s*section|incom\w*))",
                  ", ", text, flags=re.I)
    raw = re.split(r"[\n;]+|(?<=[a-z0-9)])\.\s+(?=[A-Z0-9])", text)
    clauses: list[str] = []
    for part in raw:
        # commas / ' and ' split items only when the next piece starts a new item (qty or rating or type)
        pieces = re.split(r",|\band\s+(?=(?:\d|one|two|three|four|five|six|seven|eight|nine|ten|a\s+\d|an?\s+(?:incom\w*|bus)))",
                          part, flags=re.I)
        buf = ""
        for p in pieces:
            p = p.strip()
            if not p:
                continue
            starts_item = bool(re.match(r"^(?:\(?\d|one|two|three|four|five|six|seven|eight|nine|ten|twelve|incom|main|"
                                        r"bus|out|feeder|spare|motor|pump|qty|a\s+\d|an?\s+(?:incom\w*|acb|mccb))", p, re.I))
            has_main = bool(registry.breaker_type(p.upper())) and bool(
                AF_RE.search(p.upper()) or AMP_RE.search(CT_RE.sub(" ", p.upper())))
            if buf and not starts_item and not has_main and not BUSBAR_RE.search(p.upper()) and not KW_RE.search(p.upper()):
                buf += " with " + p if not re.match(r"^\s*(?:with|c/w)\b", p, re.I) else " " + p
            else:
                if buf:
                    clauses.append(buf)
                buf = p
        if buf:
            clauses.append(buf)

    items: list[Item] = []
    for c in clauses:
        if _META_ONLY.match(c.upper()):
            continue
        it = classify(c)
        if it.kind == "note" and items and items[-1].kind in ("breaker", "motor"):
            continue  # loose words after an item ("each", "please") are not drawn
        if it.kind == "note" and re.search(r"\b(?:PANEL|BOARD|SLD|DRAWING|DIAGRAM|PROJECT)\b", c.upper()):
            continue  # the panel / project name line is used as the title, not as an item
        items.append(it)
    return items


# ------------------------------------------------------------------ Excel -> item lines

DESC_HDR = re.compile(r"DESCRIPTION|PARTICULAR|SPECIFICATION|COMPONENT|MATERIAL|\bITEMS?\b|DETAILS|EQUIPMENT", re.I)
ITEM_HDR = re.compile(r"DESCRIPTION|PARTICULAR|COMPONENT|MATERIAL|\bITEMS?\b|EQUIPMENT", re.I)
SPEC_HDR = re.compile(r"SPECIFICATION|\bSPECS?\b|\bRATINGS?\b|DETAILS", re.I)
QTY_HDR = re.compile(r"^\s*(?:QTY|QUANTITY|QNTY|NOS?\.?|NUMBERS?|UNITS?|COUNT|PCS)\b", re.I)
PANEL_HDR = re.compile(r"PANEL|BOARD|FEEDER\s*NAME|LOCATION|\bDB\b|SECTION", re.I)
BOARD_HDR = re.compile(r"PANEL|BOARD|\bDB\b", re.I)            # a column that names the board itself
TAG_HDR = re.compile(r"FEEDER|\bTAG\b|CIRCUIT|DESTINATION|\bLOAD\b", re.I)
STATUS_HDR = re.compile(r"^\s*STATUS\b", re.I)
# values of a "Section" column that are parts of one panel (iSLD), not panel names
PART_WORDS = re.compile(r"^\s*(?:INCOM\w*|OUTGO\w*|OTHERS?|METERING|BUS\s*COUPLER|MOTOR\w*|FEEDERS?)\b", re.I)
FIELD_RE = re.compile(r"\bFIELD\b|OUTSIDE\s+(?:THE\s+)?(?:BOARD|PANEL)", re.I)
SHUNT_RE = re.compile(r"SHUNT|\bS\s*/\s*T\b|TRIP\s*(?:COIL|LOCK)|\bT\s*/\s*L\b")
PROT_RE = re.compile(r"IDMT|\bO\s*/\s*C\b|\bE\s*/\s*F\b|\bDTL\b|OVER\s*-?\s*CURRENT|EARTH\s*FAULT|\bOCR\b|\bEFR\b")
# breakers / fuses that only serve the board's own control wiring (lamps, meters, SPD back-up)
CONTROL_RE = re.compile(r"\bCONTROL\b|\bFOR\s+(?:THE\s+)?(?:INDICATOR\s+|INDICATING\s+)?LAMPS?\b|\bBACK\s*-?\s*UP\b|"
                        r"\bFOR\s+(?:THE\s+)?(?:METERS?|SPD|SURGE)\b", re.I)
LAMP_WORD_RE = re.compile(r"\bLAMPS?\b|\bLIGHTS?\b|INDICAT", re.I)
LAMP_FUSE_A = 2            # the fuse drawn on each set of indicating lamps (renderer._lamps): "2A"
LAMPS_PER_SET = 3          # one set of phase indicating lamps: L1 L2 L3 (and its 2A fuse, one per phase)


def is_control(it: Item, desc: str) -> bool:
    """A breaker / fuse row that only serves the board's own control wiring (lamps, meters, SPD back-up):
    "2A FUSE C/W HOLDER", "6A MCB for control". It is not an outgoing way."""
    return it.kind == "breaker" and bool(CONTROL_RE.search(desc) or (it.btype == "FUSE_SWITCH" and 0 < (it.at or it.af) <= 10))


def row_kind(desc: str) -> str:
    """What a BOM row is, as the Excel reader treats it: classify()'s kind, or "control" for a control fuse."""
    it = classify(desc, 1)
    return "control" if is_control(it, desc) else it.kind


METER_WORD_RE = re.compile(r"\bDM\b|METER|\bMFM\b|\bVM\b|\bAM\b|\bEMS\b|\bBMS\b|\bKWH\b", re.I)


def _fuse_use(text: str) -> str:
    """What a control fuse feeds, as its description or Feeder / Tag cell says: "meter", "lamp" or "" (not said).
    "Incomer - DM" -> meter, "Incomer - lamps" -> lamp."""
    if METER_WORD_RE.search(text):
        return "meter"
    return "lamp" if LAMP_WORD_RE.search(text) else ""


def _fuse_a(c: Item) -> int:
    return c.at or c.af


def _lamp_fuse(c: Item) -> bool:
    """A control row that is the fuse drawn with the indicating lamps: one for the lamps, or a 2A fuse that does
    not say what it feeds."""
    return c.kind == "control" and (c.purpose == "lamp" or
                                    (not c.purpose and c.btype == "FUSE_SWITCH" and _fuse_a(c) == LAMP_FUSE_A))


def _meter_fuse(c: Item) -> bool:
    """A control row that is the fuse feeding the DM / meters (drawn on the DM's supply line)."""
    return c.kind == "control" and c.purpose == "meter"


def _cells(ws: Any) -> list[list[Any]]:
    rows = []
    for row in ws.iter_rows(values_only=True):
        rows.append(list(row))
    while rows and all(v in (None, "") for v in rows[-1]):
        rows.pop()
    return rows


EXAMPLE_MARK = "e.g."   # first cell of the grey example row in the downloaded template (bom_template.py)


def _no_example(rows: list[list[Any]]) -> list[list[Any]]:
    """Drop the template's example row (first cell "e.g."), so it is never read as a part if left in."""
    return [r for r in rows if not (r and str(r[0] or "").strip().lower() == EXAMPLE_MARK)]


def _excel_rows(data: bytes, name: str) -> list[tuple[str, list[list[Any]]]]:
    """(sheet name, rows) for every sheet. .xlsx / .xlsm via openpyxl, .csv via the csv module."""
    return [(sheet, _no_example(rows)) for sheet, rows in _excel_rows_raw(data, name)]


def _excel_rows_raw(data: bytes, name: str) -> list[tuple[str, list[list[Any]]]]:
    if name.lower().endswith(".csv"):
        import csv
        text = data.decode("utf-8-sig", errors="replace")
        return [(Path(name).stem, [list(r) for r in csv.reader(io.StringIO(text))])]
    if name.lower().endswith(".xls"):
        raise TextSldError("Old .xls files are not supported. Open it in Excel and save it as .xlsx, then upload again.")
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    except Exception as exc:
        raise TextSldError("The Excel file could not be opened. Upload a .xlsx or .csv file.") from exc
    return [(ws.title, _cells(ws)) for ws in wb.worksheets if ws.sheet_state == "visible"]


@dataclass
class Cols:
    """Where things are in a BOM sheet. hdr = header row index (-1: no header row)."""
    hdr: int
    desc: int
    qty: int | None = None
    panel: int | None = None      # board / panel name of each row (several boards in one sheet)
    spec: int | None = None       # rating / specification written in its own column
    tag: int | None = None        # feeder / tag: which feeder the row belongs to
    status: int | None = None     # Firm / Future
    section: int | None = None    # Incoming / Outgoing / Others (field)


def _header_cols(rows: list[list[Any]], r: int) -> Cols | None:
    heads = [str(v or "").strip() for v in rows[r]]
    filled = [h for h in heads if h]
    # a header row has several short names; a title line ("Bill of Materials by board - ...") is not one
    if len(filled) < 2 or any(len(h) > 40 for h in filled):
        return None
    usable = [i for i, h in enumerate(heads) if h and not re.search(r"CODE|\bNO\b", h, re.I)]
    desc = next((i for i in usable if ITEM_HDR.search(heads[i])), None)
    if desc is None:
        desc = next((i for i in usable if DESC_HDR.search(heads[i])), None)
    if desc is None:
        return None
    c = Cols(r, desc)
    c.qty = next((i for i, h in enumerate(heads) if QTY_HDR.search(h)), None)
    c.spec = next((i for i in usable if i != desc and SPEC_HDR.search(heads[i])), None)
    c.status = next((i for i, h in enumerate(heads) if STATUS_HDR.search(h)), None)
    taken = {desc, c.spec, c.qty, c.status}
    data = rows[r + 1:]

    def parts_only(i: int) -> bool:
        vals = [str(row[i]).strip() for row in data if i < len(row) and row[i] not in (None, "")]
        return bool(vals) and sum(1 for v in vals if PART_WORDS.match(v)) >= 0.8 * len(vals)

    for i, h in enumerate(heads):
        if i in taken or not h:
            continue
        if re.search(r"SECTION", h, re.I) and parts_only(i):
            c.section = c.section if c.section is not None else i      # Incoming / Outgoing: parts of a panel
        elif c.panel is None and BOARD_HDR.search(h) and not parts_only(i):
            c.panel = i
        elif c.tag is None and TAG_HDR.search(h):
            c.tag = i
    if c.panel is None:   # older sheets: a location / feeder name / section column names the panel
        c.panel = next((i for i, h in enumerate(heads) if i not in taken and i not in (c.section, c.tag)
                        and PANEL_HDR.search(h) and not parts_only(i)), None)
    return c


def _find_columns(rows: list[list[Any]]) -> Cols:
    """The header row and its columns. Without a header row, the column with the longest text is
    the description and a small-number column the quantity."""
    found = [c for r in range(min(len(rows), 25)) if (c := _header_cols(rows, r)) is not None]
    if found:
        return next((c for c in found if c.qty is not None), found[0])
    width = max((len(r) for r in rows), default=0)
    best, best_len = 0, -1.0
    for c in range(width):
        vals = [str(r[c]) for r in rows if c < len(r) and isinstance(r[c], str)]
        avg = sum(len(v) for v in vals) / max(len(vals), 1)
        if avg > best_len:
            best, best_len = c, avg
    qty = None
    for c in range(width):
        if c == best:
            continue
        nums = [r[c] for r in rows if c < len(r) and r[c] not in (None, "")]
        if nums and sum(1 for v in nums if UNIT_QTY.match(str(v))) >= 0.7 * len(nums):
            qty = c
            break
    return Cols(-1, best, qty)


def _to_qty(v: Any) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return int(v) if v > 0 else None
    m = UNIT_QTY.match(str(v)) or re.match(r"^\s*(\d{1,4})", str(v))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _cell(cells: list[str], i: int | None) -> str:
    return cells[i] if i is not None and i < len(cells) else ""


def _row_item(desc: str, qty: int | None, tag: str, section: str) -> tuple[Item | None, str]:
    """One BOM row -> (item to draw, or None) and a note for what is not drawn."""
    it = classify(desc, qty or 1)
    shown = f"{qty or 1} × {desc}"
    if FIELD_RE.search(section):
        return None, f"Not drawn: {shown} (outside the board)"
    if it.kind == "lamp" and re.match(r"\s*(?:CONTROL\s+|HRC\s+)?FUSE\b", desc, re.I) and \
            not re.search(r"\bWITH\b|C\s*/\s*W|&|\+|\bAND\b", desc, re.I):
        # "Control fuse | Rating not shown (lamps)": a fuse (of the lamps), not the lamps
        it.kind, it.purpose = "control", _fuse_use(f"{desc} {tag}")
        return it, ""
    if is_control(it, desc):
        # kept under the breaker above it: the fuse of its lamps / DM is drawn with them (the tag may say which)
        it.kind = "control"
        it.purpose = _fuse_use(f"{desc} {tag}")
        return it, ""
    if re.match(r"\s*OTHER", section, re.I) and it.kind not in ("busbar", "busduct", "enclosure", "note"):
        return None, f"Not drawn: {shown}"     # enclosure / earth bar rows of the "Others" section are not devices
    if it.kind == "relay" and _sym_of(it) is None and not _comp_of(it):
        # read as a relay only from a word like REF in a make / model line ("MH-C&S REF IRIPROX-1ERV5
        # 60-280VAC, AUX 18-300VDC"): no symbol says what it is, so nothing is drawn for it
        return None, f"Not drawn: {shown}"
    if it.kind == "breaker" and tag:
        # the feeder / tag column says what the breaker is for, or that it is the incomer
        extra = " incomer" if re.search(r"\bINCOM\w*|\bI\s*/\s*C\b|\bMAINS?\b", tag, re.I) else f" for {tag}"
        it = classify(desc + extra, qty or 1)
    return it, (shown if it.kind == "note" else "")


SOURCE_MAX_ROWS = 1500     # rows of the uploaded file sent back to be shown beside the drawing
SOURCE_MAX_COLS = 16


def _source(sheet: str, header: list[str], rows: list[list[str]]) -> dict[str, Any]:
    """The uploaded rows of one panel, as they are in the file, to show beside its drawing.
    Empty columns at the right are cut, long cells shortened."""
    used = max([i + 1 for r in [header, *rows] for i, c in enumerate(r) if c] or [0])
    used = min(used, SOURCE_MAX_COLS)

    def cut(r: list[str]) -> list[str]:
        r = [c[:120] for c in r[:used]]
        return r + [""] * (used - len(r))
    return {"sheet": sheet, "header": cut(header) if header else [], "rows": [cut(r) for r in rows[:SOURCE_MAX_ROWS]],
            "more": max(0, len(rows) - SOURCE_MAX_ROWS)}


AUX_RE = re.compile(r"\bAUX\w*|ACCESSOR|CONTACTS?\s+FOR\b|\bSPARES?\b")   # a part of a component, not another one


def _unplaced(items: list[Item], links: dict[int, list[str]]) -> set[int]:
    """Rows with no symbol of their own: an edited row that drew nothing, or any row that only points at a
    symbol an earlier row already draws (two kWh meter rows under one breaker; an ELR row changed to ZCT
    under a way that has a ZCT row). Each is then drawn in its own symbol."""
    out: set[int] = set()
    seen: set[str] = set()
    kept = {k for i in items if i.row >= 0 and not i.edited for k in links.get(i.row, [])}   # rows not edited
    for it in sorted((i for i in items if i.row >= 0), key=lambda i: i.row):
        keys = links.get(it.row)
        if it.kind in ("breaker", "motor", "busbar", "busduct"):
            seen.update(keys or [])
            continue
        if not keys:
            if it.edited:
                out.add(it.row)
            continue
        # a second meter row (kWh under a DM), or a row the user edited: its own symbol. Two fuse / CT rows
        # for one symbol are the same part listed twice: nothing is added for them
        if it.edited and all(k in seen or k in kept for k in keys) or \
                all(k in seen for k in keys) and it.kind in ("meter", "ammeter", "voltmeter"):
            out.add(it.row)
        seen.update(keys)
    return out


CONTROL_FUSE_COMP = "FUSE"   # renderer._comp: a plain control fuse (box in the wire) with its rating


# what a row's device is FOR: "Fuse for indicating lamps" is a fuse, "Shunt trip to incoming MCCB" a shunt trip.
# ("with" / "c/w" / "and" add parts: "fuse with phase indicating light" is a fuse AND the lamps, see _named_comps)
PURPOSE_RE = re.compile(r"\s(?:FOR|TO|FEEDING|SUPPLYING|SERVING)\s", re.I)


def _head(text: str) -> str:
    """The words that say what a row is, before what it is for ("FUSE" in "Fuse for indicating lamps")."""
    return PURPOSE_RE.split(text.upper(), maxsplit=1)[0]


def _pick_comp(text: str, found: list[tuple[str, Any]]) -> tuple[str, Any]:
    """The component a row names, out of the ones its words match: what the row IS (the words before
    "for ..."), not what it serves. Among those, the most specific name (the longest word it matches)."""
    t = text.upper()
    head = _head(text)

    def score(f: tuple[str, Any], part: str) -> int:
        return max((len(w) for w in f[1].words if w.upper() in part), default=0)

    named = [f for f in found if score(f, head) > 0]
    return max(named, key=lambda f: score(f, head)) if named else max(found, key=lambda f: score(f, t))


def _any_comp(text: str) -> str:
    """The library component whose symbol draws this text (a meter, CT, relay, fuse, a breaker with no
    rating like a bare "MCCB" ...), in its components.yaml symbol (MCCB: the bump on the wire), else "BOX"
    (a plain box with the text)."""
    reg = registry.get()
    found = [(cid, comp) for cid in reg.find(text) if (comp := reg.get(cid)) and comp.symbol]
    if not found:
        return "BOX"
    return _pick_comp(text, found)[0]


def _unread(it: Item | None) -> bool:
    """A row that draws nothing: left out, or text the app does not know (and no component of the library)."""
    return it is None or it.kind in ("note", "unknown") and not _comp_of(it)


def excel_panels(data: bytes, name: str, hints: dict[int, list[str]] | None = None,
                 used: set[int] | None = None) -> list[tuple[str, list[Item], list[str], list[str], dict[str, Any]]]:
    """Excel / CSV BOM -> [(panel name, items, skipped lines, rows left out on purpose, its rows as uploaded)]. A row with a name but no quantity and
    no description, or a new value in a board / panel column, starts a new panel. When some sheets
    list items per board (a Board column), summary sheets (totals, cable schedule, notes) are left out.
    hints: rows edited beside the drawing -> each one's cells as they were (by its line in the file). An edited
    breaker row the app cannot read is drawn as the breaker it was, with the typed text at it (its line goes in
    used); any other edited row is drawn as typed (see _unplaced)."""
    sheets = [(sheet, rows, _find_columns(rows)) for sheet, rows in _excel_rows(data, name) if rows]
    per_board = [s for s in sheets if s[2].hdr >= 0 and s[2].panel is not None and s[2].qty is not None]
    if per_board:
        sheets = per_board
    elif any(s[2].hdr >= 0 for s in sheets):
        sheets = [s for s in sheets if s[2].hdr >= 0]      # a sheet of plain notes has no header row
    panels: list[tuple[str, list[Item], list[str], list[str], dict[str, Any]]] = []
    for sheet, rows, col in sheets:
        cur_name = re.sub(r"\s*\bBOM\b\s*", " ", sheet, flags=re.I).strip() or Path(name).stem
        cur: list[Item] = []
        skipped: list[str] = []
        left_out: list[str] = []
        cur_rows: list[list[str]] = []
        header = [("" if v is None else str(v).strip()) for v in rows[col.hdr]] if col.hdr >= 0 else []
        empty_desc = 0
        future = 0

        def close() -> None:
            nonlocal cur, skipped, left_out, future, cur_rows
            if future:
                left_out.append(f"{future} row(s) marked Future in the file are drawn like the others.")
            if cur:
                panels.append((cur_name, cur, skipped, left_out, _source(sheet, header, cur_rows)))
            cur, skipped, left_out, future, cur_rows = [], [], [], 0, []

        def read(cells: list[str], row: list[Any]) -> tuple[str, int | None]:
            desc = _cell(cells, col.desc)
            spec = _cell(cells, col.spec)
            if spec and spec.lower() not in desc.lower():
                desc = f"{desc} {spec}".strip()
            return desc, (_to_qty(row[col.qty]) if col.qty is not None and col.qty < len(row) else None)

        for line, row in enumerate(rows[col.hdr + 1:], start=col.hdr + 1):
            cells = [("" if v is None else str(v).strip()) for v in row]
            if not any(cells):
                continue
            desc, qty = read(cells, row)
            board = _cell(cells, col.panel)
            if board and board != cur_name and desc:
                close()
                cur_name = board
            if not desc:
                # a panel title row: text in some column, no description, no quantity
                texts = [c for i, c in enumerate(cells) if c and i != col.qty and not re.fullmatch(r"[\d.]+", c)]
                if texts and qty is None:
                    close()
                    cur_name = texts[0][:60]
                elif qty is not None:
                    empty_desc += 1
                cur_rows.append(cells)
                continue
            cur_rows.append(cells)
            if qty is None and col.qty is None:
                q, _ = _qty(desc.upper())
                qty = q
            if re.match(r"\s*FUTURE", _cell(cells, col.status), re.I):
                future += 1
            it, note = _row_item(desc, qty, _cell(cells, col.tag), _cell(cells, col.section))
            if it is not None and qty is None and col.qty is not None and \
                    it.kind not in ("breaker", "motor", "busbar", "busduct", "enclosure"):
                # a line with no quantity in a sheet that has a Qty column is a remark, not a part to draw
                it, note = None, f"Not drawn: {desc} (no quantity)"
            was = (hints or {}).get(line)
            if was is not None and [c.strip() for c in was] != cells:
                if _unread(it) and any(was):
                    # what the user typed is kept as typed: the row stays the part it was, the text is theirs
                    old_desc, old_qty = read([c.strip() for c in was], was)
                    old, _ = _row_item(old_desc, old_qty, _cell(was, col.tag), _cell(was, col.section))
                    # only a breaker keeps what it was (its way would go): any other row is drawn as typed
                    if old is not None and old.kind in ("breaker", "motor"):
                        old.shown = desc
                        it, note = old, ""
                        if used is not None:
                            used.add(line)
                if it is not None:
                    it.edited = True
                    it.name = _cell(cells, col.desc)
                    if any(was) and it.old is None:
                        old_desc, old_qty = read([c.strip() for c in was], was)
                        it.old, _ = _row_item(old_desc, old_qty, _cell(was, col.tag), _cell(was, col.section))
                        if it.old is not None:
                            it.old.name = _cell([c.strip() for c in was], col.desc)
            if it is not None:
                it.row = len(cur_rows) - 1
            if it is None:
                left_out.append(note)
                continue
            if note:
                skipped.append(note)
            cur.append(it)
        close()
        if empty_desc and not panels:
            raise TextSldError(
                f"The description cells in '{sheet}' are empty ({empty_desc} rows have only a quantity). "
                "If the descriptions are formulas, open the file in Excel, save it, and upload it again.")
    return panels


# ------------------------------------------------------------------ items -> SLD

def _attach(items: list[Item]) -> tuple[list[Item], list[Item], list[Item]]:
    """Accessory lines go to the breaker / motor above them. Returns (owners, panel-level items, loose)."""
    owners: list[Item] = []
    panel: list[Item] = []
    loose: list[Item] = []   # accessories listed before any breaker: they belong to the incomer
    for it in items:
        if it.kind in ("breaker", "motor"):
            owners.append(it)
        elif it.kind in ACCESSORY or it.kind in ("ats", "user", "control", "comp"):
            if owners:
                owners[-1].children.append(it)
            else:
                loose.append(it)
        else:
            panel.append(it)
    return owners, panel, loose


def _kinds(it: Item) -> set[str]:
    k = set(it.extras)
    for c in it.children:
        k.add(c.kind if c.kind != "zct" else "elr")
        if c.kind == "ct" and c.ct_class == "metering":
            k.add("ct_metering")
    return k


def _extra_name(x: str) -> str:
    """How an extra reads in the summary: a component the user added by its name (ZCT), not its id."""
    c = registry.get().get(x)
    return c.name if c is not None and c.user else x


def _feeder_extras(it: Item) -> list[str]:
    k = _kinds(it)
    ex = []
    if "elr" in k:
        ex.append("ELR")
    if k & {"meter", "ammeter", "ct_metering"}:
        ex.append("METERING")
    if "relay" in k:
        ex.append("PROTECTION")
    if "lamp" in k:
        ex.append("LAMPS")
    user = set(it.user).union(*(c.user for c in it.children))
    return ex + [u for u in registry.get().user_extras if u in user]


def _lamp_count(it: Item) -> int:
    """Indicating lights listed in the rows under this breaker (0: none listed, or no count, as in "with lamps")."""
    return sum(c.qty for c in it.children if c.kind == "lamp")


def _lamp_ways(it: Item, n: int) -> int:
    """How many of the n ways of this breaker row get a set of lamps (L1 L2 L3 + 2A fuse): as many sets as
    the lights listed make, so the drawing shows what the rows list ("6 Nos indicating lights" = 2 sets).
    Fewer than one set listed (or no count) keeps lamps on every way."""
    lamps = _lamp_count(it)
    return n if lamps < LAMPS_PER_SET else min(n, math.ceil(lamps / LAMPS_PER_SET))


def lamp_sym(base: str, n: int) -> str:
    """Symbol name of the n-th set of lamps on a column, as renderer.lamp_sym draws it: LAMP, LAMP_2 ..."""
    return base if n <= 1 else f"{base}_{n}"


def _inc_lamp_sets(it: Item) -> int:
    """Give each indicating-lights row under this Incoming its own sets of L1 L2 L3 (14 lights: 5 sets) and
    return how many sets the Incoming draws. A row with no count draws one set. Rows past MAX_LAMP_SETS
    share the last set."""
    n = 0
    for c in it.children:
        if c.kind != "lamp":
            continue
        want = max(1, math.ceil((c.qty or 0) / LAMPS_PER_SET))
        c.sets = [min(n + k, MAX_LAMP_SETS) for k in range(1, want + 1)]
        c.sets = list(dict.fromkeys(c.sets))
        n = min(n + want, MAX_LAMP_SETS)
    return max(1, n)


def _lamp_note(it: Item, sets: int, where: str) -> str | None:
    """A note when more lights are listed than the drawing can show (one set L1 L2 L3 per way)."""
    lamps = _lamp_count(it)
    if lamps <= sets * LAMPS_PER_SET:
        return None
    return (f"{lamps} indicating lights are listed with {where}: the drawing shows {sets * LAMPS_PER_SET} "
            f"(one set L1 L2 L3 per way).")


def _ammeter_range(text: str) -> int | None:
    """Full scale written on an ammeter row ("4 A ammeter", "Ammeter 0-45A"); None: no range given."""
    t = re.sub(r"\d+\s*/\s*\d+\s*A", " ", text.upper())   # CT ratios are not a range
    m = re.search(r"(?:0\s*-\s*)?(\d{1,5})\s*A(?:MPS?)?\b(?!\w)", t)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _feeder_part(c: Item, extras: list[str], rating: int, own_ct: str = "") -> str | None:
    """The extra of an outgoing way that draws this accessory row (None: not one drawn on its own).
    own_ct: the protection CT ratio the way draws (an Excel BOM row gives it), else the way's rating."""
    if c.kind == "ct" and c.ct and not c.ct.startswith(f"{rating}/") and c.ct != own_ct:
        return None   # a CT of another ratio: the way draws its own {rating}/5A CT, not this one
    if c.kind in ("meter", "ammeter") or (c.kind == "ct" and c.ct_class != "protection"):
        part = "METERING"
    elif c.kind == "ct" or c.kind == "relay":
        part = "PROTECTION"
    elif c.kind in ("zct", "elr"):
        part = "ELR"
    elif c.kind == "lamp":
        part = "LAMPS"
    elif c.kind == "user":
        part = next((u for u in sorted(c.user) if u in extras), "")
    else:
        part = ""
    return part if part in extras else None


def _ct_of(it: Item, rating: int) -> str:
    for c in [it, *it.children]:
        if c.ct:
            return c.ct
    return f"{rating}/5A"


def _pick_incomers(breakers: list[Item], meta: Meta) -> tuple[list[Item], Item | None]:
    """Which breaker lines are incomers and which one is the bus coupler."""
    coupler = next((b for b in breakers if b.role == "coupler"), None)
    marked = [b for b in breakers if b.role == "incomer"]
    if marked:
        return marked, coupler
    rest = [b for b in breakers if b is not coupler]
    if not rest:
        return [], coupler
    biggest = max(b.af for b in rest)
    first = rest[0]
    if first.af == biggest:
        return [first], coupler
    acbs = [b for b in rest if b.btype == "ACB" and b.af == biggest]
    return [acbs[0] if acbs else next(b for b in rest if b.af == biggest)], coupler


def _std_busbar(a: int) -> int:
    return next((s for s in STD_BUSBAR if s >= a), a)


def _auto_page(n_cols: int) -> str:
    caps = {"A3": 16, "A2": 24, "A1": 36, "A0": 52}
    return next((p for p in PAGES if caps[p] >= n_cols), "A0")


@dataclass
class Built:
    sld: SLD
    read_as: list[str]
    notes: list[str]
    # Excel row -> the parts of the drawing it made (renderer regions: "S1:BRK", "F3", "BUS", ...)
    links: dict[int, list[str]] = field(default_factory=dict)


# an accessory row under the Incoming -> the slots of the Incoming column that draw it (renderer._below_slots)
INC_SLOTS = {"meter": ["DM", "DM_R"], "ammeter": ["AMETER"], "ammeter_x": ["AMETER_X"], "voltmeter": ["VMETER"], "selector": ["AMETER", "VMETER"],
             "spd": ["SPD", "SPD_TOP"], "zct": ["ELR"], "elr": ["ELR"], "relay": ["PROT", "ELR"],
             "lamp": ["LAMPS", "LAMPS_B", "VMETER"]}


def _inc_slots(c: Item, siblings: list[Item] | None = None) -> list[str]:
    """Slots that may draw this accessory, most likely first: build() keeps the first one the drawing has."""
    if c.kind == "selector":
        t = c.text.upper()
        return ["VMETER", "AMETER"] if "VOLT" in t else ["AMETER", "VMETER"]
    if c.kind == "ct":
        if c.ct_class == "protection":
            return ["PROT"]
        if _ammeter_ct(c, siblings or []):   # the ammeter's own CT (class 1)
            return ["AMETER", "DM", "DM_R"]
        return ["DM", "DM_R", "AMETER"]
    if c.kind == "user":
        return [f"U:{u}" for u in sorted(c.user)]
    if c.kind == "relay":   # a shunt trip / trip lockout on its own trips with the ZCT + ELR group
        t = c.text.upper()
        return ["ELR", "PROT"] if SHUNT_RE.search(t) and not PROT_RE.search(t) else ["PROT"]
    return INC_SLOTS.get(c.kind, [])


def _comp_of(c: Item) -> str:
    """An Excel row for a component the built-in groups do not draw (Time switch, Contactor, UV relay, ATS ...):
    the components.yaml id whose own symbol draws it, else ""."""
    t = c.text.upper()
    if c.kind in ("ammeter", "voltmeter"):
        # a meter row that names a more specific meter of the library ("MAXIMUM DEMAND AMMETER" is the
        # MD ammeter, three A circles, not a plain ammeter): drawn in that one's own symbol, as Edit PDF does
        reg = registry.get()
        found = [(cid, comp) for cid in reg.find(c.text) if (comp := reg.get(cid)) and comp.symbol]
        if found:
            cid, comp = _pick_comp(c.text, found)
            if comp.kind is None and comp.category == "meter":
                return cid
        return ""
    if c.kind not in ("note", "unknown", "relay", "ats"):
        return ""
    if c.kind == "relay" and _sym_of(c):
        return ""                      # O/C, E/F, S/T, T/L: drawn in the protection group
    reg = registry.get()
    # "TIME SWITCH C/W BMS" is the time switch; a row only about BMS / EMS is the DM's link (not a symbol)
    found = [(cid, comp) for cid in reg.find(c.text) if (comp := reg.get(cid)) and comp.symbol
             and comp.category != "breaker" and comp.kind in (None, "ats") and cid not in ("BMS", "EMS")
             and (c.kind != "relay" or comp.category == "relay")]
    if found:
        # the most specific name wins: "ATS c/w 2 way bypass" is the bypass ATS, not the plain ATS
        cid = _pick_comp(c.text, found)[0]
        # a row that lists more parts ("Contactor and timer"): each drawn, in the order the row names them
        named = [n for n in _named_comps(c.text) if reg.get(n) is not None and reg.get(n).symbol is not None]  # type: ignore[union-attr]
        return "+".join(named) if len(named) > 1 and cid in named else cid
    # a plain "Relay" row: the R circle. A row read as a relay only from a word like REF in a make / model
    # line ("MH-C&S REF IRIPROX-1ERV5 60-280VAC") is not drawn (listed as Not drawn), never guessed as R
    if c.kind == "relay" and re.search(r"\bRELAYS?\b", t) and reg.get("RELAY_R"):
        return "RELAY_R"
    return ""


# a meter row -> the name written in the DM box (the first of these the row names)
METER_LABELS = ("PQM", "MFM", "DPM", "PMM", "KWH_METER", "KW_METER", "PF_METER", "DM")


def _meter_label(children: list[Item]) -> str:
    reg = registry.get()
    for c in children:
        if c.kind != "meter":
            continue
        # a short name written in the row wins ("Digital Multifunction Meter (DM)" is a DM): the last one written
        t = c.text.upper()
        named = [(m.start(), tok) for cid in METER_LABELS if (comp := reg.get(cid)) and comp.symbol
                 for tok in comp.symbol.tokens[:1] for m in re.finditer(rf"\b{re.escape(tok.upper())}\b", t)]
        if named:
            return max(named)[1]
        found = set(reg.find(c.text))
        for cid in METER_LABELS:
            comp = reg.get(cid)
            if cid in found and comp and comp.symbol and comp.symbol.tokens:
                return comp.symbol.tokens[0]
        return "DM"
    return "DM"


def build(items: list[Item], meta: Meta, default_name: str = "") -> Built:
    if meta.strict:
        # an Excel BOM: a row naming a component with its own symbol is drawn as that symbol (under the
        # breaker above it), not left out as a note
        for c in items:
            if cid := _comp_of(c):
                c.kind, c.comp = "comp", cid
    owners, panel_items, loose = _attach(items)
    breakers = [o for o in owners if o.kind == "breaker"]
    motors = [o for o in owners if o.kind == "motor"]
    if not breakers and not motors:
        raise TextSldError(
            "No breaker with a rating was found. Write each item with its type and rating, for example: "
            "\"1600A 4P ACB incoming, 6 nos 250A TPN MCCB for lifts, 2 nos 15kW pump star-delta\".")

    notes: list[str] = []
    incomers, coupler = _pick_incomers(breakers, meta)
    if not incomers:
        raise TextSldError("Add the Incoming, for example: \"1600A 4P ACB incoming\".")

    # two incomers (or a coupler) -> two busbar sections
    inc_units: list[Item] = []
    for b in incomers:
        inc_units += [b] * b.qty
    two_bus = meta.busbars == 2 or coupler is not None or len(inc_units) >= 2
    if two_bus and len(inc_units) == 1 and coupler is None:
        two_bus = False
    inc_units = inc_units[:2] if two_bus else inc_units[:1]
    extra_incomers = [b for b in incomers if b.qty > (2 if two_bus else 1)]

    # loose accessories before the first breaker belong to the incomer
    inc0 = inc_units[0]
    inc0.children = loose + inc0.children
    # ammeter / voltmeter / selector / surge arrester are drawn only on the Incoming: one listed under a feeder goes there
    av = {"ammeter", "voltmeter", "selector", "spd"}
    for o in owners:
        if o is inc0 or o in inc_units:
            continue
        # (a row the user edited stays where they typed it: drawn there in its own symbol)
        moved = [c for c in o.children if c.kind in av and not c.edited and not meta.strict]
        for c in o.children:
            # a feeder draws no ammeter / voltmeter set: in an Excel BOM (or a row the user edited) the row is
            # drawn on that way, in its own symbol
            if c.kind in av and (c.edited or meta.strict):
                c.kind, c.comp = "comp", f"{_any_comp(c.text)}~{c.row}"
        if moved:
            o.children = [c for c in o.children if c not in moved]
            inc0.children += moved

    if meta.strict:   # two rows of one component under a breaker (5 TOU rows): each row is its own symbol
        for o in owners:
            seen: set[str] = set()
            for c in o.children:
                if c.kind == "comp":
                    if c.comp in seen and not AUX_RE.search(c.text.upper()):
                        c.comp = f"{c.comp.split('~')[0]}~{c.row}"
                    seen.add(c.comp)

    single = meta.voltage == "230V_1PH"

    def poles_for(b: Item) -> int:
        p = b.poles or (4 if b.btype in ("ACB", "MCCB", "ISOLATOR", "FUSE_SWITCH", "RCCB") else 1 if b.btype in ("MCB", "RCBO") else 4)
        return min(p, 2) if single else p

    # busbar
    bb_item = next((p for p in panel_items if p.kind == "busbar"), None)
    inc_max = max(b.af for b in inc_units)
    bus_rating = bb_item.rating if bb_item and bb_item.rating >= inc_max else _std_busbar(inc_max)
    if bb_item and bb_item.rating and bb_item.rating < inc_max:
        notes.append(f"Busbar {bb_item.rating}A is smaller than the Incoming {inc_max}A, so {bus_rating}A is used.")
    material = (bb_item.material if bb_item and bb_item.material else "CU")
    bus_ids = ["BS1", "BS2"] if two_bus else ["BS1"]
    busbars = [{"id": b, "rating_a": bus_rating, "material": material, "neutral": meta.neutral} for b in bus_ids]

    sections: list[dict[str, Any]] = []
    sid = 0

    def next_sid() -> str:
        nonlocal sid
        sid += 1
        return f"S{sid}"

    read_as: list[str] = []
    links: dict[int, list[str]] = {}

    def link(it: Item, keys: list[str]) -> None:
        if it.row >= 0 and keys:
            have = links.setdefault(it.row, [])
            have += [k for k in keys if k not in have]

    for i, b in enumerate(inc_units):
        brk = b.btype if b.btype in ("ACB", "MCCB", "ISOLATOR", *registry.user_breakers()) \
            else "MCCB" if b.af < 400 else "ACB"
        user = set(b.user).union(*(c.user for c in b.children))
        # BMS / EMS rows not under a breaker (panel notes) tell what the first Incoming's DM reports to
        side = [pi for pi in panel_items if pi.kind == "note" and _dm_link(pi.text.upper()) != "EMS" or
                pi.kind == "note" and EMS_RE.search(pi.text.upper())] if i == 0 else []
        all_txt = " ".join([b.text, *(c.text for c in b.children), *(pi.text for pi in side)]).upper()
        relays = [c.text.upper() for c in b.children if c.kind == "relay"]
        # a shunt trip / trip lockout on its own belongs to the ZCT + ELR group, not to IDMTL protection
        only_trip = bool(relays) and all(SHUNT_RE.search(t) and not PROT_RE.search(t) for t in relays)
        # the first ammeter row is the Incoming's own ammeter; a later one written with its own range
        # ("4 A ammeter") is one more ammeter, drawn beside it
        extra_am: list[int] = []
        own = False
        own_range: int | None = None
        for c in b.children:
            if c.kind != "ammeter":
                continue
            r = _ammeter_range(c.text)
            if own and r is not None:
                extra_am += [r] * max(1, min(c.qty or 1, 6))
                c.kind = "ammeter_x"
            elif not own:
                own_range = r
            own = True
        k = _kinds(b)
        params = {"breaker": brk, "rating_a": b.af, "trip_a": min(b.at or b.af, b.af), "poles": poles_for(b),
                  "ct_ratio": _ct_of(b, b.af), "mfm": "meter" in k, "av_meters": bool(k & {"ammeter", "voltmeter", "selector"}),
                  "lamps": "lamp" in k, "spd": "spd" in k or any(p.kind == "spd" for p in panel_items),
                  "protection": "relay" in k and not only_trip, "elr": "elr" in k,
                  "dm_link": _dm_link(all_txt),
                  "pole_text": "4P" if re.search(r"\b4\s*P\b|\b4\s*POLES?\b", b.text, re.I) else "",
                  "extras": [u for u in registry.get().user_extras if u in user], "extra_ammeters": extra_am[:6]}
        spd_rows = [c for c in [*b.children, *panel_items] if c.kind == "spd"]
        cls = next((m for c in spd_rows if (m := re.search(r"\bCL(?:ASS)?\.?\s*(I{1,3}|[123])\b", c.text.upper()))), None)
        if cls:   # "Lightning Surge Arresters, Class 1": drawn and counted as class 1
            params["spd_class"] = {"I": 1, "II": 2, "III": 3}.get(cls.group(1)) or int(cls.group(1))
        if meta.strict:
            params["parts"] = _listed_parts(b.children)
            params["ammeter_a"] = own_range      # "Digital Ammeter (0-3600A)": drawn as 0-3600A
            params["comps"] = list(dict.fromkeys(c.comp for c in b.children if c.kind == "comp"))
            params["labels"] = _row_labels(b.children)
            params["dm_label"] = _meter_label(b.children)
            # a shunt trip / trip lockout row without an O/C or E/F relay row is still drawn (in the
            # protection group), unless a ZCT + ELR is there to trip it
            if only_trip and "elr" not in k:
                params["protection"] = True
        name = "Incoming" if len(inc_units) == 1 else f"Incoming {i + 1}"
        inc_sid = next_sid()
        sections.append({"id": inc_sid, "type": "INCOMER", "name": name, "busbar_section": bus_ids[min(i, len(bus_ids) - 1)],
                         "params": params})
        link(b, [f"{inc_sid}:BRK"])
        # a BMS / EMS row ("Breaker Management System (BMS)") is the link box drawn beside the DM
        if params["mfm"]:
            for c in [*b.children, *side]:
                if c.kind == "note" and (BMS_RE.search(c.text.upper()) or EMS_RE.search(c.text.upper())):
                    link(c, [f"{inc_sid}.EMS"])
                    c.kind = "link_box"
        if params["lamps"]:
            params["lamp_sets"] = _inc_lamp_sets(b)
        if meta.strict:   # an Excel BOM: a 2A control fuse is drawn only when a row lists it
            params["meter_fuse_a"] = params["lamp_fuse_a"] = 0
        # several lamp fuse rows (two sets, two "Fuse" rows): each is the fuse of its own share of the sets
        lfus = [c for c in b.children if c.kind == "control" and params["lamps"] and _lamp_fuse(c)]
        for c in b.children:
            if c.kind == "comp":
                link(c, [f"{inc_sid}:C:{c.comp}"])
                continue
            if c.kind == "control":
                # the fuse of the Incoming's lamps / DM is drawn with them, with the rating the row gives;
                # other control rows are not drawn
                if params["lamps"] and _lamp_fuse(c):
                    m, n, k = params["lamp_sets"], len(lfus), lfus.index(c)
                    c.sets = list(range(k * m // n + 1, (k + 1) * m // n + 1)) or [min(k + 1, m)]
                    link(c, [f"{inc_sid}:{k}" for k in INC_SLOTS["lamp"]])
                    params["lamp_fuse_a"] = _fuse_a(c) or LAMP_FUSE_A
                elif (params["mfm"] or params["av_meters"]) and (_meter_fuse(c) or meta.strict and not c.purpose):
                    c.purpose = "meter"     # it marks the meter's fuse on the drawing
                    link(c, [f"{inc_sid}:{k}" for k in ("DM", "DM_R", "AMETER", "VMETER")])
                    params["meter_fuse_a"] = _fuse_a(c) or LAMP_FUSE_A
                continue
            link(c, [f"{inc_sid}:{k}" for k in _inc_slots(c, b.children)])
        if params["lamps"] and (lamp_note := _lamp_note(b, params["lamp_sets"], f"the {name}")):
            notes.append(lamp_note)
        if i == 0:
            for pi in panel_items:
                if pi.kind == "spd":
                    link(pi, [f"{inc_sid}:SPD", f"{inc_sid}:SPD_TOP"])
        parts = [p for p, on in (("CT " + params["ct_ratio"], True), (f"meter (DM/{params['dm_link']})", params["mfm"]),
                                 ("ammeter / voltmeter", params["av_meters"]),
                                 (", ".join(f"{extra_am.count(a)} × ammeter 0-{a}A" for a in dict.fromkeys(extra_am)), bool(extra_am)), ("lamps", params["lamps"]),
                                 ("surge arrester", params["spd"]), ("ZCT + ELR" if registry.builtin_zct() else "ELR", params["elr"]),
                                 ("protection relays", params["protection"])) if on]
        parts += [registry.get().get(u).name for u in params["extras"]]  # type: ignore[union-attr]
        read_as.append(f"{name}: {b.af}AF/{params['trip_a']}AT {_pole_txt(params['poles'], brk)} {brk}, " + ", ".join(parts))
        if any(c.kind == "ats" for c in b.children):
            notes.append("ATS / changeover listed with the Incoming is not drawn as a symbol yet.")

    if two_bus:
        cb = coupler or inc_units[0]
        cbrk = cb.btype if cb.btype in ("ACB", "MCCB") else "ACB" if cb.af >= 400 else "MCCB"
        sections.append({"id": next_sid(), "type": "BUS_COUPLER", "name": "Bus Coupler", "busbar_section": "BS1",
                         "params": {"breaker": cbrk, "rating_a": cb.af, "trip_a": min(cb.at or cb.af, cb.af), "poles": poles_for(cb)}})
        read_as.append(f"Bus coupler: {cb.af}A {cbrk}" + ("" if coupler else " (same as the Incoming)"))
        if coupler is not None:
            link(coupler, ["COUPLER"])

    # feeders: every other breaker line, quantity expanded
    used = set(map(id, inc_units))
    feeder_lines = [b for b in breakers if b is not coupler and (id(b) not in used or b.qty > inc_units.count(b))]
    feeders: list[dict[str, Any]] = []
    f_no = 0
    for b in feeder_lines:
        n = b.qty - inc_units.count(b) if id(b) in used else b.qty
        if n <= 0:
            continue
        ftype = {"FUSE_SWITCH": "FUSE_SWITCH"}.get(b.btype, b.btype) if b.btype != "ACB" else "MCCB"
        if b.btype == "ACB":
            notes.append(f"{b.af}A ACB feeder is drawn as an MCCB feeder (ACB is used for the Incoming here).")
        extras = _feeder_extras(b)
        # an Excel BOM: the way draws only the protection symbols its rows list (a protection CT row alone
        # draws the CT), with the CT ratio the row gives
        f_parts: list[str] | None = None
        m_parts: list[str] = []
        f_ct = ""
        f_comps = list(dict.fromkeys(c.comp for c in b.children if c.kind == "comp"))
        # an Excel BOM: a component row is drawn on as many ways as its quantity says (1 relay under 4 MCBs:
        # the first way only), and each row is its own symbol
        comp_ways = {c.comp: min(n, max(1, c.qty)) if meta.strict else n for c in b.children if c.kind == "comp"}
        if meta.strict:
            f_parts = [k for k in _listed_parts(b.children) if k in ("CT_P", "OC", "EF", "ST", "TL")]
            # METERING draws only what its rows list: the metering CT, the meter (DM / kWh ...)
            # (a CT of another ratio is not this way's: the 200/5A CT of the next panel is not drawn on 40A ways)
            m_parts = [k for k, ok in (("CT_M", lambda c: c.kind == "ct" and c.ct_class != "protection" and (
                           not c.ct or c.ct.startswith(f"{b.af}/") or c.ct == f_ct)),
                                       ("DM", lambda c: c.kind == "meter")) if any(ok(c) for c in b.children)]
            if not m_parts and "METERING" in extras:
                extras.remove("METERING")        # no meter or CT row of its own: nothing to draw
            if f_parts and "PROTECTION" not in extras:
                extras.append("PROTECTION")
            elif not f_parts and "PROTECTION" in extras:
                extras.remove("PROTECTION")      # no O/C, E/F, S/T, T/L or protection CT row: nothing to draw
            f_ct = next((c.ct for c in b.children if c.kind == "ct" and c.ct_class == "protection" and c.ct), "")
        load = b.load or ("Spare" if b.spare else "")
        end = "DB" if re.search(r"DB", load.upper()) else "SB" if re.search(r"\bSB|MSB|SSB", load.upper()) else \
            "MCC" if "MCC" in load.upper() else "LOAD"
        ids = [f"F{f_no + k + 1}" for k in range(n)]
        # lamps only on as many ways as the lights listed make sets (6 lights on 3 ways: the first 2 ways)
        lamp_ways = _lamp_ways(b, n) if "LAMPS" in extras else 0
        lamp_ids = ids[:lamp_ways]
        trip = f"/{min(b.at or b.af, b.af)}AT" if b.btype in ("MCCB", "ACB") else ""
        if lamp_ways and (lamp_note := _lamp_note(b, lamp_ways, f"{n} × {b.af}A {ftype.replace('_', ' ')}")):
            notes.append(lamp_note)
        # each row points at its own part of the way: the breaker, or the extra that draws the accessory
        link(b, [f"{i}:BRK" for i in ids])
        # an Excel BOM: a 2A control fuse is drawn only when a row lists it (0: not drawn)
        fuses = {"meter_fuse_a": 0 if meta.strict else LAMP_FUSE_A, "lamp_fuse_a": 0 if meta.strict else LAMP_FUSE_A}
        for c in b.children:
            if c.kind == "comp":
                link(c, [f"{i}:C:{c.comp}" for i in ids[:comp_ways[c.comp]]])
                continue
            if c.kind == "control":
                # the fuse drawn with each set of lamps / each DM, with the rating the row gives; others are not drawn
                if _lamp_fuse(c) and lamp_ids:
                    link(c, [f"{i}:LAMPS" for i in lamp_ids])
                    fuses["lamp_fuse_a"] = _fuse_a(c) or LAMP_FUSE_A
                elif (_meter_fuse(c) or meta.strict and not c.purpose) and "METERING" in extras:
                    c.purpose = "meter"
                    link(c, [f"{i}:METERING" for i in ids])
                    fuses["meter_fuse_a"] = _fuse_a(c) or LAMP_FUSE_A
                continue
            # a row with nothing of its own on the drawing points at nothing (never the whole way)
            part = _feeder_part(c, extras, b.af, f_ct)
            if part:
                link(c, [f"{i}:{part}" for i in (lamp_ids if part == "LAMPS" else ids)])
        for k in range(n):
            f_no += 1
            feeders.append({"id": f"F{f_no}", "type": ftype, "rating_a": b.af, "trip_a": min(b.at or b.af, b.af),
                            "poles": poles_for(b), "load_name": (load or "Load") if n == 1 or not load else load,
                            "load_type": end, "extras": extras if k < lamp_ways else [x for x in extras if x != "LAMPS"],
                            "parts": ((f_parts or []) + m_parts) if meta.strict else f_parts if "PROTECTION" in extras else None, "ct_ratio": f_ct,
                            "comps": [x for x in f_comps if k < comp_ways[x]], "meter_label": _meter_label(b.children) if meta.strict else "DM",
                            "labels": _row_labels(b.children, n) if meta.strict else {}, **fuses})
        names = [_extra_name(x) + (f" on {lamp_ways} of {n}" if x == "LAMPS" and lamp_ways < n else "") for x in extras]
        ex = f" + {', '.join(names)}" if extras else ""
        read_as.append(f"{n} × {b.af}{'AF' if trip else 'A'}{trip} {_pole_txt(poles_for(b), ftype)} {ftype.replace('_', ' ')}"
                       f"{' – ' + load if load else ''}{ex}")

    motors_out: list[dict[str, Any]] = []
    m_no = 0
    for mo in motors:
        ids = [f"M{m_no + k + 1}" for k in range(mo.qty)]
        link(mo, ids)
        for c in mo.children:
            if c.kind != "control":
                link(c, ids)
        for _ in range(mo.qty):
            m_no += 1
            motors_out.append({"id": f"M{m_no}", "kw": mo.kw, "starter": mo.starter, "load_name": mo.load or "Motor",
                               "extras": _feeder_extras(mo)})
        st = {"STAR_DELTA": "Star-Delta", "DOL": "DOL"}.get(mo.starter, "starter by size")
        read_as.append(f"{mo.qty} × {mo.kw:g} kW motor feeder ({st}) – {mo.load or 'Motor'}")

    if not feeders and not motors_out:
        raise TextSldError("Only the Incoming was found. Add the outgoing feeders, for example: "
                           "\"4 nos 100A TPN MCCB for lighting\".")

    # feeders on one or two busbars
    halves = [feeders] if not two_bus else [feeders[: math.ceil(len(feeders) / 2)], feeders[math.ceil(len(feeders) / 2):]]
    for i, part in enumerate(halves):
        if part:
            loads = {f["load_name"] for f in part} - {"Load"}
            name = f"Outgoing – {loads.pop()}" if len(loads) == 1 and len(part) > 1 else "Outgoing Feeders"
            sections.append({"id": next_sid(), "type": "OUTGOING", "name": name, "busbar_section": bus_ids[i],
                             "feeders": part})
    if motors_out:
        sections.append({"id": next_sid(), "type": "MOTOR_FEEDER", "name": "Motor Feeders", "busbar_section": bus_ids[-1],
                         "motors": motors_out})

    # Other section: busduct header + enclosure
    other: dict[str, Any] = {}
    for pi in panel_items:
        if pi.kind == "busbar":
            link(pi, ["BUS"])
    duct = [p for p in panel_items if p.kind == "busduct"]
    for d in duct:
        link(d, ["HEADER"])
    if duct:
        d = duct[0]
        other.update({"header": True, "header_csa": d.rating or bus_rating, "header_qty": sum(x.qty for x in duct),
                      "header_desc": d.text[:80]})
        read_as.append(f"Busduct header: {d.rating or bus_rating}A ({sum(x.qty for x in duct)} set)")
    enc = [p for p in panel_items if p.kind == "enclosure"]
    for e in enc:
        u = e.text.upper()
        if "COSMOS" in u:
            other["enclosure_type"] = "COSMOS"
        elif "COLUMNAR" in u or "SWITCHBOARD" in u:
            other["enclosure_type"] = "SWITCHBOARD_COLUMNAR"
        if WP_RE.search(u):
            other["wp_normal"] = "WP"
    sections.append({"id": next_sid(), "type": "OTHER", "name": "Other", "busbar_section": "BS1", "params": other})
    read_as.insert(len(inc_units) + (1 if two_bus else 0),
                   f"Busbar: {bus_rating}A {'copper' if material == 'CU' else 'aluminium'}, "
                   f"{'full' if meta.neutral == 'FULL' else 'half'} neutral" + (", 2 sections" if two_bus else ""))

    for e in extra_incomers:
        notes.append(f"{e.qty} × {e.af}A Incoming breakers were listed; the drawing shows {len(inc_units)}.")
    for p in panel_items:
        if p.kind == "note":
            notes.append(f"Not drawn: {p.text}")
            registry.log_unrecognized("prompt/excel", p.text)
    for o in owners:
        for c in o.children:
            if c.kind == "note":
                notes.append(f"Not drawn: {c.text}")
                registry.log_unrecognized("prompt/excel", c.text)
    # control fuses / MCBs that are not the fuse drawn with a set of lamps (the same row on every feeder once)
    notes += _merge_notes([f"Not drawn: {c.qty} × {c.text} (control wiring, the BOM adds it by rule)"
                           for o in owners for c in o.children if c.kind == "control" and c.row not in links])

    n_cols = len(feeders) + len(motors_out) + len(inc_units) * 2 + (1 if two_bus else 0)
    page = meta.page if meta.page != "AUTO" else _auto_page(n_cols)
    from sld_builder import next_drawing_no
    sld = SLD.model_validate({
        "project": {"name": meta.name or default_name or "Untitled Panel", "drawing_no": meta.drawing_no or next_drawing_no(),
                    "date": date.today().isoformat()},
        "page": {"size": page, "orientation": meta.orientation},
        "supply": {"source": meta.source, "voltage": meta.voltage},
        "busbar_sections": busbars,
        "sections": sections,
    })
    if meta.page == "AUTO":
        read_as.append(f"Page: {page} {meta.orientation} (picked for {len(feeders) + len(motors_out)} outgoing feeders)")
    final = _to_symbols(_drawn_only(sld, links), items)
    sld.row_text = _row_text(final, items)
    return Built(sld, read_as, notes, final)


def add_question(body: str, it: Item) -> str | None:
    """What to ask when an "add ..." cannot be done as written (None: it can).
    Asks for the one thing that is missing, in the user's own words."""
    words = re.sub(r"^(?:PLEASE\s+)?(?:ADD|INSERT|INCLUDE|PUT)\b", "", re.sub(r"\s+", " ", body).strip(), flags=re.I)
    words = words.strip(" .,")
    up = words.upper()
    brk = re.search(r"\b(ACB|MCCB|MCB|RCCB|RCBO|ELCB|ISOLATOR|FUSE\s*SWITCH|SFU|BREAKER)S?\b", up)
    if brk and not re.search(r"\d+(?:\.\d+)?\s*A\b|\d+\s*AMPS?\b", up):
        name = brk.group(1)
        return f"What rating is the {name}? For example: add 2 nos 63A TPN {name}."
    if re.search(r"\b(MOTOR|PUMP|FAN|BLOWER|COMPRESSOR|CHILLER)S?\b", up) and not re.search(r"\d+(?:\.\d+)?\s*(?:KW|HP)\b", up):
        return "What size is the motor? For example: add a 15 kW pump."
    if not words:
        return ("What do you want to add? For example: an ammeter, a voltmeter, a DM, "
                "or a breaker with its rating like 63A TPN MCCB.")
    if it.kind == "breaker" and not it.af:
        name = it.btype.replace("_", " ") if it.btype else "breaker"
        return f"What rating is the {name}? For example: add 2 nos 63A TPN {name}."
    if it.kind == "motor" and not it.kw:
        return "What size is the motor? For example: add a 15 kW pump."
    if it.kind in ("unknown", "note"):
        return (f"I don't know \"{words}\" yet. Is it a breaker (give its rating, like 63A MCCB), "
                "a meter (ammeter, voltmeter, DM), or another part? You can also add it in Components.")
    return None


BMS_RE = re.compile(r"\bBMS\b|BUILDING\s+MANAGEMENT|BREAKER\s+MANAGEMENT")
EMS_RE = re.compile(r"\bEMS\b|ENERGY\s+MANAGEMENT")


def _dm_link(text: str) -> str:
    """What the DM reports to, as written in the rows: EMS, BMS or both."""
    bms, ems = bool(BMS_RE.search(text)), bool(EMS_RE.search(text))
    return "EMS/BMS" if bms and ems else "BMS" if bms else "EMS"


def _ct_text(c: Item, style: str, ways: int = 1) -> str:
    """The text written at a CT, from its Excel row ("4 Nos 2500/5A CT, Cl 5P10, 15VA"): ratio, class, burden.
    style: metering (DM's CT), protection (relays' CT) or ammeter. ways: the ways the row's quantity is for."""
    if not c.ct:
        return ""
    t = c.text.upper()
    prim, sec = c.ct[:-1].split("/")
    m = re.search(r"\b(5P\s*\d+|10P\s*\d+|PX)\b", t)
    cls = m.group(1).replace(" ", "") if m else ""
    if not cls and (m := re.search(r"\bCL(?:ASS)?\.?\s*(\d+(?:\.\d+)?)", t)):
        cls = m.group(1)
    va = f"{m.group(1)}VA" if (m := re.search(r"(\d+(?:\.\d+)?)\s*VA\b", t)) else ""
    qty = max(1, (c.qty or 1) // max(1, ways))
    if style == "protection":
        lines = [f"{qty}x{prim}/", f"{sec}A CT", f"CL {cls}" if cls else "", va]
    elif style == "ammeter":
        lines = [f"{qty}x{c.ct} CT", " ".join(x for x in (f"CL{cls}" if cls else "", va) if x)]
    else:
        lines = [c.ct, "CT" + (f" CL{cls}" if cls else ""), va]
    return "\n".join(x for x in lines if x)


def _row_labels(children: list[Item], ways: int = 1) -> dict[str, str]:
    """The text at each symbol as the Excel rows write it, so editing a row changes the drawing's text too."""
    out: dict[str, str] = {}
    mine: set[str] = set()      # labels an edited row set: the first row no longer wins them

    def put(key: str, txt: str, c: Item) -> None:
        if txt and (key not in out or c.edited and key not in mine):
            out[key] = txt
            if c.edited:
                mine.add(key)

    for c in children:
        t = c.text.upper()
        if c.kind == "ct":
            key, style = ("CT_P", "protection") if c.ct_class == "protection" else \
                ("CT_A", "ammeter") if _ammeter_ct(c, children) else ("CT_M", "metering")
            put(key, c.shown or _ct_text(c, style, ways), c)
        elif c.kind == "voltmeter":
            m = re.search(r"0\s*-\s*(\d+)\s*(K?V)\b", t)
            put("VM", c.shown or (f"0-{m.group(1)}{m.group(2)}" if m else ""), c)
        elif c.kind == "comp":
            put(f"C:{c.comp}", c.shown or c.text.strip(), c)
    return out


SHOWN_IN_LABEL = ("ct", "voltmeter", "comp")    # an unread edited row of these: its text is the symbol's own label


def _row_text(links: dict[int, list[str]], items: list[Item]) -> dict[str, str]:
    """An edited row the app could not read: its typed text, at its symbol ("F3.DM|F3:METERING" -> text)."""
    out: dict[str, str] = {}
    for it in items:
        if it.shown and it.kind not in SHOWN_IN_LABEL and links.get(it.row):
            out[links[it.row][0]] = it.shown
    return out


AMMETER_CT_RE = re.compile(r"AMMETER|\bCL(?:ASS)?\.?\s*1(?:\.0)?\b")


def _ammeter_ct(c: Item, siblings: list[Item]) -> bool:
    """The ammeter's own CT: a CT row that says so, or a class 1 CT under a breaker that has an ammeter row
    (a class 1 CT with no ammeter is the meter's CT)."""
    t = c.text.upper()
    return c.kind == "ct" and c.ct_class != "protection" and (
        "AMMETER" in t or bool(AMMETER_CT_RE.search(t)) and any(s.kind == "ammeter" for s in siblings))


def _listed_parts(children: list[Item]) -> list[str]:
    """The ammeter / voltmeter / protection symbols the rows under an Incoming list (schema.INCOMER_PARTS)."""
    out: list[str] = []
    for c in children:
        t = c.text.upper()
        if c.kind in ("ammeter", "voltmeter") and re.search(r"\bSEL(?:ECTOR)?\b", t):
            out += (_sym_of(c) or "").split("+")     # the meter and its selector switch
        elif "SELECTOR" in t:               # "Ammeter Selector / CT Circuits" is the selector, whatever else it names
            out.append("VS" if "VOLT" in t else "AS")
        elif c.kind == "ammeter":
            out.append("AM")
        elif c.kind == "ct" and c.ct_class == "protection":
            out.append("CT_P")
        elif _ammeter_ct(c, children):
            out.append("CT_A")              # the ammeter's own CT only when a row lists it
        elif c.kind in ("voltmeter", "relay"):
            out += [k for k in (_sym_of(c) or "").split("+") if k in INCOMER_PARTS]
    return list(dict.fromkeys(out))


def _sym_of(c: Item) -> str | None:
    """The one symbol an accessory row draws (renderer p.sym names): DM, CT_M, OC, EF ... None: no single one."""
    t = c.text.upper()
    if c.kind in ("ammeter", "voltmeter") and re.search(r"\bSEL(?:ECTOR)?\b", t):
        return "AM+AS" if c.kind == "ammeter" else "VM+VS"    # "Ammeter c/w selector switch": both
    if "SELECTOR" in t:
        return "VS" if "VOLT" in t else "AS"
    if c.kind == "meter":   # "Digital meter (DM) with BMS interface" is the DM: what it comes with is not it
        main = JOIN_RE.split(_head(t))[0]
        return "EMS" if re.search(r"INTERFACE|\bSYSTEM\b|\bGATEWAY\b", main) else "DM"
    if c.kind == "ammeter":
        return "AM"
    if c.kind == "voltmeter":
        return "VM"
    if c.kind == "selector":
        return "VS" if "VOLT" in t else "AS"
    if c.kind == "ct":
        return "CT_P" if c.ct_class == "protection" else "CT_M"
    if c.kind == "relay":
        # trip lockout first: "Trip Lockout Relay (T/L)" also matches the shunt trip words ("TRIP LOCK")
        if re.search(r"LOCK\s*-?\s*OUT|\bT\s*/\s*L\b", t):
            return "TL"
        ef = re.search(r"EARTH|\bE\s*/\s*F\b|\bDTL\b|\bEFR?\b", t)
        if ef and re.search(r"OVER\s*CURRENT|\bOCR?\b|\bO\s*/\s*C\b", t):
            return "OC+EF"   # "Combine EF/OCR (IDMTL)": both relays
        if ef:
            return "EF"
        if re.search(r"OVER\s*CURRENT|\bOCR?\b|\bO\s*/\s*C\b", t):
            return "OC"
        if re.search(r"IDMT|PROTECTION", t):
            return "OC+EF"   # one "IDMTL protection relay" row: the drawing shows it as IDMTL O/C + DTL E/F
        if SHUNT_RE.search(t):
            return "ST"
        return None
    if c.kind in ("zct", "elr"):
        return c.kind.upper()
    if c.kind == "spd":   # "Fuse for surge arrestor": the arrester's back-up fuse, not the arrester
        # its fuse / disconnect switch is the arrester's back-up, drawn as the fuse before it
        return "SFU" if re.search(r"\bFUSE|SWITCH|DISCONNECT|ISOLAT|\bMCB\b", _head(t).upper()) else "SPD"
    if c.kind == "control" and re.search(r"SURGE|ARREST|\bSPD\b", t):
        return "SFU"     # the back-up fuse of the surge arrester
    if c.kind == "lamp":   # the lamps of a set, not its 2A fuse; on the Incoming, the row's own sets
        return "+".join(lamp_sym("LAMP", n) for n in c.sets) if c.sets else "LAMP"
    if c.kind == "control":
        if c.purpose == "meter":
            return "MFU"     # the DM's supply fuse
        return "+".join(lamp_sym("LFU", n) for n in c.sets) if c.sets else "LFU"   # the fuse of each set of lamps
    return None


def _to_symbols(links: dict[int, list[str]], items: list[Item]) -> dict[int, list[str]]:
    """A row that draws one symbol points at that symbol ("F3.DM"), with its group as the fallback
    ("F3.DM|F3:METERING": the app marks the first of these the drawing has)."""
    by_row = {it.row: it for it in items if it.row >= 0}
    out: dict[int, list[str]] = {}
    for row, keys in links.items():
        it = by_row.get(row)
        sym = _sym_of(it) if it is not None else None
        if not sym:
            out[row] = keys
            continue
        res = []
        for k in keys:
            if ":" not in k or k.endswith(":BRK"):
                res.append(k)
                continue
            sid = k.split(":")[0]
            for s in sym.split("+"):
                s = "CT_A" if s.startswith("CT") and k.endswith(":AMETER") else s
                res.append(f"{sid}.{s}|{k}")
        out[row] = res
    return out


def _drawn_only(sld: SLD, links: dict[int, list[str]]) -> dict[int, list[str]]:
    """An Incoming accessory row points at ONE slot: the first of its candidates the drawing really has
    (a metering CT is drawn with the DM, not with the ammeter as well)."""
    from renderer import _below_slots   # late: matplotlib is loaded only when links are made
    inc_ids = {s.id for s in sld.sections if s.type == "INCOMER"}
    have = {f"{s.id}:{k}" for s in sld.sections if s.type == "INCOMER" for k in _below_slots(s)}
    out: dict[int, list[str]] = {}
    for row, keys in links.items():
        inc = [k for k in keys if k.split(":")[0] in inc_ids]
        rest = [k for k in keys if k.split(":")[0] not in inc_ids]
        first = next((k for k in inc if k in have), None)
        if first or rest:
            out[row] = ([first] if first else []) + rest
    return out


def _pole_txt(p: int, dev: str) -> str:
    from schema import pole_label
    return pole_label(p, dev)


# ------------------------------------------------------------------ entry points

def from_prompt(text: str) -> Built:
    items = prompt_items(text)
    meta = _meta(text)
    if meta.page not in ("AUTO", *options_page_values()):
        meta.page = "AUTO"
    return build(items, meta)


def options_page_values() -> list[str]:
    return [p["value"] if isinstance(p, dict) else p for p in options()["page_sizes"]]


def _merge_notes(notes: list[str]) -> list[str]:
    """The same note on every feeder (a control fuse per way) is listed once, with how many times."""
    counts: dict[str, int] = {}
    for n in notes:
        counts[n] = counts.get(n, 0) + 1
    return [n if k == 1 else f"{n} - {k} rows" for n, k in counts.items()]


def from_excel(data: bytes, name: str, page: str = "AUTO", hints: dict[int, list[str]] | None = None,
               used: set[int] | None = None) -> list[dict[str, Any]]:
    """Every panel in the file -> {name, sld | error, read_as, notes}. hints / used: see excel_panels."""
    panels = excel_panels(data, name, hints, used)
    if not panels:
        raise TextSldError("No item rows were found. The sheet needs a Description (or Inventory Description) "
                           "column and a Qty column.")
    out = []
    for pname, items, skipped, left_out, source in panels:
        meta = Meta(name=pname, page=page, strict=True)
        if sum(1 for i in items if i.kind == "breaker" and i.role == "coupler") or \
                sum(i.qty for i in items if i.kind == "breaker" and i.role == "incomer") >= 2:
            meta.busbars = 2
        try:
            fresh = copy.deepcopy(items)        # build() files rows under their breakers: a second build starts again
            moved = {it.row for it in items if _replaces(it)}
            # rows that are now another part count as the part they were, until they are drawn over it: the
            # other rows keep their places (a DM row stays THE meter when a ZCT row is changed to a DM)
            work = [_as_was(it) if it.row in moved else it for it in items]
            b = build(work, meta, pname)
            lost = _unplaced(work, b.links) - moved
            if lost or moved:
                b = _place_lost(fresh, lost, moved, meta, pname)
            out.append({"name": pname, "sld": b.sld.model_dump(), "read_as": b.read_as,
                        "notes": b.notes + _merge_notes(left_out), "error": None, "source": source,
                        "links": {str(r): keys for r, keys in b.links.items()}})
        except TextSldError as e:
            out.append({"name": pname, "sld": None, "read_as": [], "notes": skipped, "error": str(e),
                        "source": source})
        except Exception as e:  # a pydantic error on an odd sheet: report it on that panel only
            out.append({"name": pname, "sld": None, "read_as": [], "notes": skipped,
                        "error": f"This panel could not be drawn: {e}", "source": source})
    return out


# words that join the parts one row lists: "fuse WITH lamps", "MCB C/W lamp", "contactor AND timer", "fuse + lamps"
JOIN_RE = re.compile(r"\s+(?:WITH|C\s*/\s*W|C\.W\.|AND)\s+|\s+W\s*/\s*|\s*[&+,]\s*", re.I)
LAMP_SET_COMP = "LAMPSET"   # renderer._comp: a set of indicating lamps L1 L2 L3 with its fuse


def _named_comps(text: str) -> list[str]:
    """Every part a row names, in the order it names them: "fuse with phase indicating light" is a fuse and the
    lamps, "MCB c/w indicating lamp" an MCB and a lamp, "ATS c/w 2 way bypass" one part (the longest name the
    words make wins over the shorter ones inside it). Words after "for ..." say what it serves and add nothing.
    A plain fuse is a control fuse (FUSE); a fuse with indicating lamps is one set of lamps (LAMPSET).
    BOX when nothing in the library draws it."""
    reg = registry.get()
    head = _head(text)
    cands: list[tuple[int, int, int, str]] = []
    for cid in reg.find(head):
        comp = reg.get(cid)
        if comp is None or comp.symbol is None:
            continue
        cands += [(e - st, st, e, cid) for st, e in reg.spans(cid, head)]
    # the row's phrases: "Earth leakage relay | ZCT" (each names ONE part: "relay" inside it is not another one)
    cuts = [0] + [x for m in JOIN_RE.finditer(head) for x in m.span()] + [len(head)]
    phrases = list(zip(cuts[::2], cuts[1::2]))
    used: set[int] = set()
    at: dict[str, int] = {}
    for n, st, e, cid in sorted(cands, key=lambda c: (-c[0], c[1])):
        hit = {i for i, (a0, a1) in enumerate(phrases) if st < a1 and a0 < e}
        if cid in at or not hit or hit & used:
            continue
        used |= hit
        at[cid] = st
    ids = sorted(at, key=lambda c: at[c])
    if len(ids) > 1:   # "c/w BMS": the link of the meter, not a part of its own
        ids = [c for c in ids if c not in ("BMS", "EMS")]
    # "fuse" on its own is the small control fuse, not an HRC fuse switch
    if "FUSE_SWITCH" in ids and not re.search(r"\bHRC\b|SWITCH|\bSFU\b|\bFSU\b|\bSDF\b", head):
        ids[ids.index("FUSE_SWITCH")] = CONTROL_FUSE_COMP
    if CONTROL_FUSE_COMP in ids and "INDICATOR_LAMP" in ids:
        ids[ids.index(CONTROL_FUSE_COMP)] = LAMP_SET_COMP
        ids.remove("INDICATOR_LAMP")
    return ids or ["BOX"]


def _parts(it: Item) -> list[str]:
    """The parts a row names. Its Item cell says what it is ("elr" with a Specification "(lamps)" left from
    before is an ELR); the Specification counts only when the Item cell names nothing the library draws."""
    if it.name.strip():
        named = _named_comps(it.name)
        if named != ["BOX"]:
            return named
    return _named_comps(it.text)


def _new_comp(it: Item) -> str:
    """The symbol(s) an edited row that is now something else is drawn in, joined by "+" when it names several
    ("FUSE", "LAMPSET", "MCB+INDICATOR_LAMP")."""
    return "+".join(_parts(it))


NOT_SWAPPED = ("breaker", "motor", "busbar", "busduct", "enclosure", "unknown")   # a BMS note row is the link box


def _replaces(it: Item) -> bool:
    """An existing row the user changed into ANOTHER part (a ZCT row now "fuse with lamps", a DM row now a
    contactor): drawn in place of the part it was. Not a new row, not a way (breaker / motor: its own edit), and
    not the same part with other words (a CT ratio, "Indicating lamp" -> "phase indicating lamps")."""
    old = it.old
    if not it.edited or old is None or old.kind in NOT_SWAPPED or not it.text.strip():
        return False
    return it.kind != old.kind or _parts(it) != _parts(old)


def _as_was(it: Item) -> Item:
    """The part an edited row was (its old reading, in its place in the rows)."""
    old = copy.deepcopy(it.old)
    assert old is not None
    old.row, old.edited = it.row, False
    return old


def _place_lost(items: list[Item], lost: set[int], moved: set[int], meta: Meta, pname: str) -> Built:
    """Edited rows. An existing row the user changed into another part (moved) is drawn where the part it was is:
    the old part is drawn, then replaced in place (SLD.swaps). A row the drawing has no place of its own for
    (lost: added in the table, or one whose old part another row also draws) goes under its breaker in its own
    symbol (a plain box with its text if the library has none), so every edit shows."""
    def as_comp(it: Item) -> None:
        it.text, it.shown = it.shown or it.text, ""
        it.kind, it.comp = "comp", f"{_new_comp(it)}~{it.row}"

    fresh = copy.deepcopy(items)
    swap: dict[int, list[str]] = {}
    for i, it in enumerate(fresh):
        if it.row not in lost and it.row not in moved:
            continue
        old = it.old
        if old is not None and (it.row in moved or old.kind not in NOT_SWAPPED):
            text = it.shown or it.text
            swap[it.row] = [f"{_new_comp(it)}~{it.row}", text]
            fresh[i] = _as_was(it)
        elif it.row in lost:
            as_comp(it)
    later = copy.deepcopy(fresh)
    b = build(fresh, meta, pname)
    if not swap:
        return b
    owners: dict[str, list[int]] = {}
    for row, keys in b.links.items():
        for k in keys:
            owners.setdefault(k.split("|")[0], []).append(row)
    placed: dict[int, list[str]] = {}   # row -> the symbol keys it is drawn in place of (one per way it is in)
    taken: set[str] = set()
    for row in swap:
        keys = [k.split("|")[0] for k in b.links.get(row) or []]
        # its own symbol in every way the row is in. One that another row lists too (two CT rows for one CT)
        # stays for that row: the edit is drawn beside it instead
        ok = [k for k in dict.fromkeys(keys) if k not in taken and ":BRK" not in k and owners.get(k) == [row]]
        if ok and len(ok) == len(set(keys)):
            placed[row] = ok
            taken.update(ok)
        else:   # its old part is not drawn, or another row draws it too: read as typed after all
            for it, orig in zip(later, items):
                if it.row == row:
                    it.__dict__.update(copy.deepcopy(orig).__dict__)
                    as_comp(it)
    if len(placed) < len(swap):
        b = build(later, meta, pname)
    for row, keys in placed.items():
        have = {k.split("|")[0] for k in b.links.get(row) or []}
        if all(k in have for k in keys):
            for k in keys:
                b.sld.swaps[k] = swap[row]
            b.links[row] = keys
    return b


def from_rows(panel: str, sheet: str, header: list[str], rows: list[list[str]], page: str = "AUTO",
              basis: list[list[str] | None] | None = None) -> dict[str, Any]:
    """One panel again from its rows as the user edited them beside the drawing (the same reading as an
    uploaded file: the rows are read as a CSV of that sheet). Returns {name, sld | error, read_as, notes, source}.
    basis: each row's cells as they were last read as a part (None for a new row). An edited row the app cannot
    read is drawn as that part, with the typed text at it; source.basis says what each row is now read from."""
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    line = 0
    if header:
        w.writerow(header)
        line = 1
    kept: list[int] = []                    # the rows written (blank rows are not): line -> row in rows
    hints: dict[int, list[str]] = {}
    for i, r in enumerate(rows):
        if any(str(c).strip() for c in r):
            w.writerow([str(c) for c in r])
            if basis is not None:          # a row added here ([]): edited, with nothing it was before
                was = basis[i] if i < len(basis) else None
                hints[line] = [str(c) for c in was or []]
            kept.append(i)
            line += 1
    used: set[int] = set()
    first = 1 if header else 0
    source: dict[str, Any] = {"sheet": sheet, "header": header, "rows": rows, "more": 0}
    try:
        found = from_excel(buf.getvalue().encode("utf-8"), f"{sheet or panel}.csv", page, hints, used)
    except TextSldError as e:
        return {"name": panel, "sld": None, "read_as": [], "notes": [], "error": str(e), "source": source}
    source["basis"] = [r for r in rows]
    for ln in used:
        i = kept[ln - first]
        if not hints[ln]:
            continue
        source["basis"][i] = hints[ln]
    # the rows of one panel: keep its name, and every edited row in its source (one panel, even if read as more)
    p = next((x for x in found if x["sld"]), found[0])
    p["name"] = panel
    p["source"] = source
    if p.get("links"):      # read without the blank rows: point at the rows as the user has them
        p["links"] = {str(kept[int(r)]): keys for r, keys in p["links"].items() if int(r) < len(kept)}
    if p["sld"]:
        p["sld"]["project"]["name"] = panel
    if len(found) > 1:
        p["notes"] = [*p["notes"], f"These rows read as {len(found)} panels; only one is drawn. "
                      "Keep one panel's rows here, without a title row in between."]
    return p
