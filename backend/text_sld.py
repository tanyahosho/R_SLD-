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

import io
import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import registry
from schema import SLD, options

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
    children: list["Item"] = field(default_factory=list)  # accessory lines listed under this breaker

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

    # an accessory line: the first kind that matches, in this order
    for kind in ("ats", "zct", "elr"):
        if _is(main, kind):
            it.kind = kind
            return it
    ct = CT_RE.search(main)
    if ct or _is(main, "ct"):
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
    text = re.sub(r"\b(?:with|and|plus)\s+(?:a\s+|an\s+|one\s+|1\s+)?(?=(?:bus\s*-?\s*coupler|b\s*/\s*c\b|bus\s*section|incomer))",
                  ", ", text, flags=re.I)
    raw = re.split(r"[\n;]+|(?<=[a-z0-9)])\.\s+(?=[A-Z0-9])", text)
    clauses: list[str] = []
    for part in raw:
        # commas / ' and ' split items only when the next piece starts a new item (qty or rating or type)
        pieces = re.split(r",|\band\s+(?=(?:\d|one|two|three|four|five|six|seven|eight|nine|ten|a\s+\d|an?\s+(?:incomer|bus)))",
                          part, flags=re.I)
        buf = ""
        for p in pieces:
            p = p.strip()
            if not p:
                continue
            starts_item = bool(re.match(r"^(?:\(?\d|one|two|three|four|five|six|seven|eight|nine|ten|twelve|incom|main|"
                                        r"bus|out|feeder|spare|motor|pump|qty|a\s+\d|an?\s+(?:incomer|acb|mccb))", p, re.I))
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


def _cells(ws: Any) -> list[list[Any]]:
    rows = []
    for row in ws.iter_rows(values_only=True):
        rows.append(list(row))
    while rows and all(v in (None, "") for v in rows[-1]):
        rows.pop()
    return rows


def _excel_rows(data: bytes, name: str) -> list[tuple[str, list[list[Any]]]]:
    """(sheet name, rows) for every sheet. .xlsx / .xlsm via openpyxl, .csv via the csv module."""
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
    if it.kind == "breaker" and (CONTROL_RE.search(desc) or (it.btype == "FUSE_SWITCH" and 0 < (it.at or it.af) <= 10)):
        return None, f"Not drawn: {shown} (control wiring, the BOM adds it by rule)"
    if re.match(r"\s*OTHER", section, re.I) and it.kind not in ("busbar", "busduct", "enclosure", "note"):
        return None, f"Not drawn: {shown}"     # enclosure / earth bar rows of the "Others" section are not devices
    if it.kind == "breaker" and tag:
        # the feeder / tag column says what the breaker is for, or that it is the incomer
        extra = " incomer" if re.search(r"\bINCOM\w*|\bI\s*/\s*C\b|\bMAINS?\b", tag, re.I) else f" for {tag}"
        it = classify(desc + extra, qty or 1)
    return it, (shown if it.kind == "note" else "")


def excel_panels(data: bytes, name: str) -> list[tuple[str, list[Item], list[str], list[str]]]:
    """Excel / CSV BOM -> [(panel name, items, skipped lines, rows left out on purpose)]. A row with a name but no quantity and
    no description, or a new value in a board / panel column, starts a new panel. When some sheets
    list items per board (a Board column), summary sheets (totals, cable schedule, notes) are left out."""
    sheets = [(sheet, rows, _find_columns(rows)) for sheet, rows in _excel_rows(data, name) if rows]
    per_board = [s for s in sheets if s[2].hdr >= 0 and s[2].panel is not None and s[2].qty is not None]
    if per_board:
        sheets = per_board
    elif any(s[2].hdr >= 0 for s in sheets):
        sheets = [s for s in sheets if s[2].hdr >= 0]      # a sheet of plain notes has no header row
    panels: list[tuple[str, list[Item], list[str], list[str]]] = []
    for sheet, rows, col in sheets:
        cur_name = re.sub(r"\s*\bBOM\b\s*", " ", sheet, flags=re.I).strip() or Path(name).stem
        cur: list[Item] = []
        skipped: list[str] = []
        left_out: list[str] = []
        empty_desc = 0
        future = 0

        def close() -> None:
            nonlocal cur, skipped, left_out, future
            if future:
                left_out.append(f"{future} row(s) marked Future in the file are drawn like the others.")
            if cur:
                panels.append((cur_name, cur, skipped, left_out))
            cur, skipped, left_out, future = [], [], [], 0

        for row in rows[col.hdr + 1:]:
            cells = [("" if v is None else str(v).strip()) for v in row]
            if not any(cells):
                continue
            desc = _cell(cells, col.desc)
            spec = _cell(cells, col.spec)
            if spec and spec.lower() not in desc.lower():
                desc = f"{desc} {spec}".strip()
            qty = _to_qty(row[col.qty]) if col.qty is not None and col.qty < len(row) else None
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
                continue
            if qty is None and col.qty is None:
                q, _ = _qty(desc.upper())
                qty = q
            if re.match(r"\s*FUTURE", _cell(cells, col.status), re.I):
                future += 1
            it, note = _row_item(desc, qty, _cell(cells, col.tag), _cell(cells, col.section))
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
        elif it.kind in ACCESSORY or it.kind == "ats":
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
    return ex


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


def build(items: list[Item], meta: Meta, default_name: str = "") -> Built:
    owners, panel_items, loose = _attach(items)
    breakers = [o for o in owners if o.kind == "breaker"]
    motors = [o for o in owners if o.kind == "motor"]
    if not breakers and not motors:
        raise TextSldError(
            "No breaker with a rating was found. Write each item with its type and rating, for example: "
            "\"1600A 4P ACB incomer, 6 nos 250A TPN MCCB for lifts, 2 nos 15kW pump star-delta\".")

    notes: list[str] = []
    incomers, coupler = _pick_incomers(breakers, meta)
    if not incomers:
        raise TextSldError("Add an incomer, for example: \"1600A 4P ACB incomer\".")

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

    single = meta.voltage == "230V_1PH"

    def poles_for(b: Item) -> int:
        p = b.poles or (4 if b.btype in ("ACB", "MCCB", "ISOLATOR", "FUSE_SWITCH", "RCCB") else 1 if b.btype in ("MCB", "RCBO") else 4)
        return min(p, 2) if single else p

    # busbar
    bb_item = next((p for p in panel_items if p.kind == "busbar"), None)
    inc_max = max(b.af for b in inc_units)
    bus_rating = bb_item.rating if bb_item and bb_item.rating >= inc_max else _std_busbar(inc_max)
    if bb_item and bb_item.rating and bb_item.rating < inc_max:
        notes.append(f"Busbar {bb_item.rating}A is smaller than the incomer {inc_max}A, so {bus_rating}A is used.")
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
    for i, b in enumerate(inc_units):
        k = _kinds(b)
        brk = b.btype if b.btype in ("ACB", "MCCB", "ISOLATOR") else "MCCB" if b.af < 400 else "ACB"
        all_txt = " ".join([b.text, *(c.text for c in b.children)]).upper()
        relays = [c.text.upper() for c in b.children if c.kind == "relay"]
        # a shunt trip / trip lockout on its own belongs to the ZCT + ELR group, not to IDMTL protection
        only_trip = bool(relays) and all(SHUNT_RE.search(t) and not PROT_RE.search(t) for t in relays)
        params = {"breaker": brk, "rating_a": b.af, "trip_a": min(b.at or b.af, b.af), "poles": poles_for(b),
                  "ct_ratio": _ct_of(b, b.af), "mfm": "meter" in k, "av_meters": bool(k & {"ammeter", "voltmeter", "selector"}),
                  "lamps": "lamp" in k, "spd": "spd" in k or any(p.kind == "spd" for p in panel_items),
                  "protection": "relay" in k and not only_trip, "elr": "elr" in k,
                  "dm_link": "BMS" if re.search(r"\bBMS\b", all_txt) and not re.search(r"\bEMS\b", all_txt) else "EMS",
                  "pole_text": "4P" if re.search(r"\b4\s*P\b|\b4\s*POLES?\b", b.text, re.I) else ""}
        name = "Incomer" if len(inc_units) == 1 else f"Incomer {i + 1}"
        sections.append({"id": next_sid(), "type": "INCOMER", "name": name, "busbar_section": bus_ids[min(i, len(bus_ids) - 1)],
                         "params": params})
        parts = [p for p, on in (("CT " + params["ct_ratio"], True), (f"meter (DM/{params['dm_link']})", params["mfm"]),
                                 ("ammeter / voltmeter", params["av_meters"]), ("lamps", params["lamps"]),
                                 ("surge arrester", params["spd"]), ("ZCT + ELR", params["elr"]),
                                 ("protection relays", params["protection"])) if on]
        read_as.append(f"{name}: {b.af}AF/{params['trip_a']}AT {_pole_txt(params['poles'], brk)} {brk}, " + ", ".join(parts))
        if any(c.kind == "ats" for c in b.children):
            notes.append("ATS / changeover listed with the incomer is not drawn as a symbol yet.")

    if two_bus:
        cb = coupler or inc_units[0]
        cbrk = cb.btype if cb.btype in ("ACB", "MCCB") else "ACB" if cb.af >= 400 else "MCCB"
        sections.append({"id": next_sid(), "type": "BUS_COUPLER", "name": "Bus Coupler", "busbar_section": "BS1",
                         "params": {"breaker": cbrk, "rating_a": cb.af, "trip_a": min(cb.at or cb.af, cb.af), "poles": poles_for(cb)}})
        read_as.append(f"Bus coupler: {cb.af}A {cbrk}" + ("" if coupler else " (same as the incomer)"))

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
            notes.append(f"{b.af}A ACB feeder is drawn as an MCCB feeder (ACB is used for incomers here).")
        extras = _feeder_extras(b)
        load = b.load or ("Spare" if b.spare else "")
        end = "DB" if re.search(r"DB", load.upper()) else "SB" if re.search(r"\bSB|MSB|SSB", load.upper()) else \
            "MCC" if "MCC" in load.upper() else "LOAD"
        for k in range(n):
            f_no += 1
            feeders.append({"id": f"F{f_no}", "type": ftype, "rating_a": b.af, "trip_a": min(b.at or b.af, b.af),
                            "poles": poles_for(b), "load_name": (load or "Load") if n == 1 or not load else load,
                            "load_type": end, "extras": extras})
        ex = f" + {', '.join(extras)}" if extras else ""
        trip = f"/{min(b.at or b.af, b.af)}AT" if b.btype in ("MCCB", "ACB") else ""
        read_as.append(f"{n} × {b.af}{'AF' if trip else 'A'}{trip} {_pole_txt(poles_for(b), ftype)} {ftype.replace('_', ' ')}"
                       f"{' – ' + load if load else ''}{ex}")

    motors_out: list[dict[str, Any]] = []
    m_no = 0
    for mo in motors:
        for _ in range(mo.qty):
            m_no += 1
            motors_out.append({"id": f"M{m_no}", "kw": mo.kw, "starter": mo.starter, "load_name": mo.load or "Motor",
                               "extras": _feeder_extras(mo)})
        st = {"STAR_DELTA": "Star-Delta", "DOL": "DOL"}.get(mo.starter, "starter by size")
        read_as.append(f"{mo.qty} × {mo.kw:g} kW motor feeder ({st}) – {mo.load or 'Motor'}")

    if not feeders and not motors_out:
        raise TextSldError("Only an incomer was found. Add the outgoing feeders, for example: "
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
    duct = [p for p in panel_items if p.kind == "busduct"]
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
        notes.append(f"{e.qty} × {e.af}A incomers were listed; the drawing shows {len(inc_units)}.")
    for p in panel_items:
        if p.kind == "note":
            notes.append(f"Not drawn: {p.text}")
            registry.log_unrecognized("prompt/excel", p.text)
    for o in owners:
        for c in o.children:
            if c.kind == "note":
                notes.append(f"Not drawn: {c.text}")
                registry.log_unrecognized("prompt/excel", c.text)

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
    return Built(sld, read_as, notes)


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


def from_excel(data: bytes, name: str, page: str = "AUTO") -> list[dict[str, Any]]:
    """Every panel in the file -> {name, sld | error, read_as, notes}."""
    panels = excel_panels(data, name)
    if not panels:
        raise TextSldError("No item rows were found. The sheet needs a Description (or Inventory Description) "
                           "column and a Qty column.")
    out = []
    for pname, items, skipped, left_out in panels:
        meta = Meta(name=pname, page=page)
        if sum(1 for i in items if i.kind == "breaker" and i.role == "coupler") or \
                sum(i.qty for i in items if i.kind == "breaker" and i.role == "incomer") >= 2:
            meta.busbars = 2
        try:
            b = build(items, meta, pname)
            out.append({"name": pname, "sld": b.sld.model_dump(), "read_as": b.read_as,
                        "notes": b.notes + _merge_notes(left_out), "error": None})
        except TextSldError as e:
            out.append({"name": pname, "sld": None, "read_as": [], "notes": skipped, "error": str(e)})
        except Exception as e:  # a pydantic error on an odd sheet: report it on that panel only
            out.append({"name": pname, "sld": None, "read_as": [], "notes": skipped,
                        "error": f"This panel could not be drawn: {e}"})
    return out
