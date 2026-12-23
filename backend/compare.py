"""Compare several SLDs and BOMs: read each upload (JSON, image or PDF) into an SLD and build its BOM,
or read a BOM sheet (Excel / CSV) as it is, then line the BOMs up side by side. Drawings are read without AI (PDF text, else free OCR);
numbers come from code. The LLM only answers chat questions about the comparison."""
from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import os
import re
from typing import Any

from pydantic import ValidationError

import llm
import ocr_reader
import pdf_reader
from bom_engine import BUSBAR, ENCL, MAIN, METER, bom_counts, build_bom
from other import other_details
from schema import SLD, IncomerParams

MAX_FILES = 6          # whole SLDs (one uploaded file = one SLD, however many pages/panels)
MAX_PANELS = 200       # panels across all uploaded SLDs
MAX_BYTES = 30 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
PDF_TYPE = "application/pdf"
BOM_EXT = (".xlsx", ".xlsm", ".csv")   # a BOM sheet, compared as it is


class CompareError(ValueError):
    """User-facing problem with one upload."""


def _decode(data_b64: str) -> bytes:
    if "," in data_b64[:100] and data_b64.startswith("data:"):
        data_b64 = data_b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(data_b64, validate=False)
    except (binascii.Error, ValueError):
        raise CompareError("The file could not be read.") from None
    if not raw:
        raise CompareError("The file is empty.")
    if len(raw) > MAX_BYTES:
        raise CompareError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    return raw


def _mime(name: str, mime: str) -> str:
    mime = (mime or "").lower()
    low = name.lower()
    if low.endswith(".json"):
        return "application/json"
    if low.endswith(".pdf"):
        return PDF_TYPE
    if low.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if low.endswith(".png"):
        return "image/png"
    if low.endswith(".webp"):
        return "image/webp"
    return mime


def _ai_allowed() -> bool:
    """Reading drawings with Gemini is OFF by default (free limits); set READ_DRAWINGS_WITH_AI=1 to allow."""
    return os.getenv("READ_DRAWINGS_WITH_AI", "0").strip().lower() in ("1", "true", "yes")


Region = dict[str, float] | None


def _panels(name: str, got: list[tuple[str, SLD, list[str], Region]], source: str
            ) -> list[tuple[str, SLD, str, list[str], Region]]:
    return [(f"{name} · {panel}" if panel else name, sld, source, notes, region)
            for panel, sld, notes, region in got]


def _scan_size_hint(raw: bytes) -> str:
    """Why a scanned PDF could not be read: the size of the pictures on its pages. A whole A1 / A0 drawing
    squeezed into a picture of ~2000 pixels makes its labels only a few pixels high, too small for OCR."""
    try:
        import pymupdf
        sizes = []
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            for page in doc:
                imgs = page.get_images()
                if imgs:
                    w, h = max(((im[2], im[3]) for im in imgs), key=lambda s: s[0] * s[1])
                    sizes.append((w, h))
    except Exception:  # only a hint: never fail the upload because of it
        return "The picture may be too small or blurry."
    if not sizes:
        return "The picture may be too small or blurry."
    w, h = max(sizes, key=lambda s: s[0] * s[1])
    small = max(w, h) < 5000
    return (f"The pages are pictures of about {w} x {h} pixels"
            + (", so the text on the drawing is only a few pixels high: too small to read. "
               "Scan the full-size sheet at 300 dpi or more." if small else
               ". The scan may be blurry or faint."))


def _ocr(name: str, raw: bytes, is_pdf: bool, why: str) -> list[tuple[str, SLD, str, list[str], Region]]:
    """Picture of a drawing -> free offline OCR -> the same rules as PDF text. Falls back to AI only
    when READ_DRAWINGS_WITH_AI is on."""
    if not ocr_reader.available():
        problem = "Free OCR is not installed (pip install rapidocr_onnxruntime)."
    else:
        try:
            pages, meta = ocr_reader.pdf_pages(raw) if is_pdf else ocr_reader.image_pages(raw)
            total = meta.pop("_total_pages", len(pages))
            got = pdf_reader.from_words(pages, meta, name, ocr=True)
            if total > len(pages) and got:
                got[0][2].append(f"This scanned PDF has {total} pages; OCR read the first {len(pages)} "
                                 "(each scanned page takes a while). A PDF exported from CAD is read in full.")
            for _, _, notes, _ in got:
                notes[:1] = [notes[0].replace("Read from the PDF text", "Read by OCR")] if notes else []
                notes.append("OCR can misread small or blurry text. Please check the values.")
            return _panels(name, got, "ocr")
        except pdf_reader.NoSldText:
            problem = ("OCR found no breakers with ratings (for example '63AF/63AT TPN MCCB'). "
                       + (_scan_size_hint(raw) if is_pdf else "The picture may be too small or blurry.")
                       + " A PDF exported from CAD (with real text) is read in seconds and much better.")
        except ValueError as e:
            problem = str(e)
    if not _ai_allowed():
        raise CompareError(f"{why} {problem}".strip())
    try:
        sld = llm.read_drawing(raw, PDF_TYPE if is_pdf else "image/png", name)
    except llm.LLMUnavailable as e:
        raise CompareError(f"{why} {problem} AI reading failed too: {e}".strip()) from None
    if sld is None:
        raise CompareError(f"{why} {problem} AI could not read it either.".strip())
    return [(name, sld, "ai", ["AI read this drawing. Please check the values."], None)]


def read_sld(name: str, mime: str, data_b64: str) -> list[tuple[str, SLD, str, list[str], Region]]:
    """Upload -> one (name, SLD, source, notes) per panel. No AI by default.
    Source: 'json' (SLD file), 'pdf' (PDF text read by rules), 'ocr' (picture read by free OCR +
    rules), 'ai' (only when READ_DRAWINGS_WITH_AI=1). A drawing with several panels gives several
    entries, named "<file> · <panel>"."""
    raw = _decode(data_b64)
    kind = _mime(name, mime)
    if kind == PDF_TYPE:
        try:
            got = pdf_reader.read(raw, name)
        except pdf_reader.PdfReadError as e:
            raise CompareError(str(e)) from None
        except pdf_reader.NoSldText as e:
            # Scan / image export / unreadable fonts / text drawn as lines: read the picture instead
            return _ocr(name, raw, True, "" if e.reason == "image" else f"{e}")
        if got is None:
            return _ocr(name, raw, True, "PDF text reading is not installed (pip install pdfplumber).")
        return _panels(name, got, "pdf")
    if kind == "application/json":
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise CompareError("The JSON file is not valid JSON.") from None
        if isinstance(data, dict) and isinstance(data.get("sld"), dict):
            data = data["sld"]  # a saved generate result
        try:
            sld = SLD.model_validate(data)
        except ValidationError as e:
            first = e.errors()[0]
            loc = ".".join(str(x) for x in first["loc"])
            raise CompareError(f"The JSON is not an SLD this app can read ({loc}: {first['msg']}).") from None
        return [(name, sld, "json", [], None)]
    if kind in IMAGE_TYPES:
        return _ocr(name, raw, False, "")
    raise CompareError("Upload an SLD (PDF, JPG, PNG, WEBP or JSON) or a BOM (XLSX or CSV).")


# ------------------------------------------------------------------ BOM sheets

def is_bom(name: str) -> bool:
    return name.lower().endswith(BOM_EXT)


_H_QTY = re.compile(r"\b(qty|quantity|qnty|quan)\b", re.I)
_H_ITEM = re.compile(r"\b(item|description|particulars?|material|component|equipment)\b", re.I)
_H_NOT_ITEM = re.compile(r"\b(no|sr|s\.?no|code|ref)\b\.?|#", re.I)
_H_SPEC = re.compile(r"\b(spec\w*|rating|details?|size|type)\b", re.I)
_H_CAT = re.compile(r"^\s*(category|group)\b", re.I)
_H_UNIT = re.compile(r"^\s*(unit|uom|u\.o\.m\.?)\s*$", re.I)
_TOTAL = re.compile(r"^\s*(sub\s*-?\s*)?total\b|grand\s+total", re.I)


def _cells(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _header_map(row: list[str]) -> dict[str, int] | None:
    """Which column holds what, if this row is a BOM header (it needs a qty and an item column)."""
    cols: dict[str, int] = {}
    for i, h in enumerate(row):
        if not h or len(h) > 40:
            continue
        if "qty" not in cols and _H_QTY.search(h) and "price" not in h.lower():
            cols["qty"] = i
        elif "item" not in cols and _H_ITEM.search(h) and not _H_NOT_ITEM.search(h):
            cols["item"] = i
        elif "spec" not in cols and _H_SPEC.search(h):
            cols["spec"] = i
        elif "category" not in cols and _H_CAT.search(h):
            cols["category"] = i
        elif "unit" not in cols and _H_UNIT.search(h):
            cols["unit"] = i
    return cols if "qty" in cols and "item" in cols else None


def _guess_category(text: str) -> str:
    t = text.upper()
    if re.search(r"\bBUS\s*-?BAR|\bBUSBAR", t):
        return BUSBAR
    if re.search(r"AMMETER|VOLTMETER|\bMETER|\bMFM\b|\bCT\b|SELECTOR|INDICAT|\bLAMP|\bVAF\b|\bKWH", t):
        return METER
    if re.search(r"\b(ACB|MCCB|MCB|RCCB|RCBO|ELCB|ELR|SFU|FSU|SDF|FUSE|ISOLATOR|CONTACTOR|CHANGE\s*-?OVER|ATS|VCB)\b", t):
        return MAIN
    if re.search(r"ENCLOSURE|CUBICLE|PANEL\s+BOARD|CABINET", t):
        return ENCL
    return "Other"


def _num(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.match(r"^\s*(\d+(?:\.\d+)?)", _cells(v))
    return float(m.group(1)) if m else None


def _sheets(name: str, raw: bytes) -> list[tuple[str, list[list[Any]]]]:
    if name.lower().endswith(".csv"):
        text = raw.decode("utf-8-sig", errors="replace")
        return [(name, list(csv.reader(io.StringIO(text))))]
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise CompareError("The Excel file could not be opened. Save it as .xlsx and upload it again.") from None
    out = [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    wb.close()
    # this app's own BOM export: the consolidated sheet is the whole BOM once (the other repeats it by section)
    out.sort(key=lambda s: 0 if "consolidated" in s[0].lower() else 1)
    return out


def read_bom(name: str, data_b64: str) -> tuple[list[dict[str, Any]], list[str]]:
    """A BOM sheet (Excel / CSV) -> BOM rows as they are written, no AI. The first sheet with a header
    row that has a qty column and an item / description column is read."""
    raw = _decode(data_b64)
    for title, rows in _sheets(name, raw):
        for h in range(min(len(rows), 40)):
            cols = _header_map([_cells(v) for v in rows[h]])
            if not cols:
                continue
            got: list[dict[str, Any]] = []
            for r in rows[h + 1:]:
                cell = lambda k: _cells(r[cols[k]]) if k in cols and cols[k] < len(r) else ""  # noqa: E731
                item, spec = cell("item"), cell("spec")
                qty = _num(r[cols["qty"]]) if cols["qty"] < len(r) else None
                if not item or not qty or qty <= 0 or _TOTAL.search(item):
                    continue
                got.append({"section_id": "BOM", "section_name": title, "category": cell("category")
                            or _guess_category(f"{item} {spec}"), "item": item, "spec": spec, "qty": qty,
                            "unit": _unit(cell("unit")), "tags": ""})
            if got:
                notes = [f"Sheet '{title}', read as written."]
                if "category" not in cols:
                    notes.append("The sheet has no Category column: categories were guessed from the item names.")
                return got, notes
    raise CompareError("No BOM table was found. The sheet needs a header row with a Qty column and an "
                       "Item or Description column.")


def analyse_bom(name: str, rows: list[dict[str, Any]], notes: list[str] | None = None) -> dict[str, Any]:
    """One uploaded BOM -> the same shape as an analysed SLD, without a drawing."""
    return {
        "name": name, "source": "bom", "sld": None, "bom": rows, "counts": {},
        "summary": {"incomers": [], "busbars": [], "supply": "", "sections": 0, "feeders": 0, "motors": 0,
                    "main_devices": int(sum(r["qty"] for r in rows if r["category"] == MAIN)),
                    "bom_lines": len(rows), "enclosure": ""},
        "other": None, "notes": notes or [],
    }


# the same component written in a different order or case still lines up ("MCCB" + "630A TPN" = "630A TPN MCCB")
_STOP = {"NO", "NOS", "OF", "WITH", "CW", "AND", "THE", "FOR"}
_UNITS = {"NO": "No", "NOS": "No", "NUMBER": "No", "NUMBERS": "No", "EA": "No", "EACH": "No", "PC": "No",
          "PCS": "No", "SET": "Set", "SETS": "Set", "M": "m", "MTR": "m", "MTRS": "m", "METER": "m",
          "METRE": "m", "RMT": "m", "LOT": "Lot", "LS": "Lot"}


def _unit(text: Any) -> str:
    u = re.sub(r"[^A-Z]", "", str(text or "").upper())
    return _UNITS.get(u, str(text).strip() if u else "No")


def _match_key(row: dict[str, Any]) -> tuple[str, str]:
    text = re.sub(r"\bAMPS?\b", "A", f"{row['item']} {row['spec']}".upper()).replace("C/W", " ")
    toks = sorted(t for t in re.findall(r"[A-Z0-9.]+", text) if t not in _STOP)
    return " ".join(toks), _unit(row.get("unit", ""))


def _summary(sld: SLD, lines: list[Any], other: dict[str, Any]) -> dict[str, Any]:
    incomers = [s.params for s in sld.sections if isinstance(s.params, IncomerParams)]
    return {
        "incomers": [f"{p.breaker} {p.rating_a}A {p.poles}P" for p in incomers],
        "busbars": [f"{b.id} {b.rating_a}A {b.material}" for b in sld.busbar_sections],
        "supply": f"{sld.supply.source}, {sld.supply.voltage}",
        "sections": sum(1 for s in sld.sections if s.type != "OTHER"),
        "feeders": sum(len(s.feeders) for s in sld.sections),
        "motors": sum(len(s.motors) for s in sld.sections),
        "main_devices": sum(ln.qty for ln in lines if ln.category == MAIN),
        "bom_lines": len(lines),
        "enclosure": f"{other['enclosure']['enclosure_type']}, "
                     f"{other['enclosure']['total_height_mm']}H x {other['enclosure']['total_width_mm']}W x "
                     f"{other['enclosure']['total_depth_mm']}D mm",
    }


def analyse(name: str, sld: SLD, source: str, notes: list[str] | None = None) -> dict[str, Any]:
    """One SLD -> everything the compare view shows for it."""
    lines = build_bom(sld)
    other = other_details(sld)
    return {
        "name": name, "source": source, "sld": sld.model_dump(),
        "bom": [ln.to_dict() for ln in lines], "counts": bom_counts(sld, lines),
        "summary": _summary(sld, lines, other), "other": other, "notes": notes or [],
    }


def _n_slds(items: list[dict[str, Any]]) -> int:
    return max((it.get("sld_index", 0) for it in items), default=-1) + 1


def compare(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Line up whole SLDs: every panel's BOM is added into its SLD (``sld_index``), then one row per
    (category, item, spec, unit) with a qty per SLD. Panels of the same SLD are never compared."""
    n = _n_slds(items)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for it in items:
        idx = it.get("sld_index", 0)
        for ln in it["bom"]:
            key = _match_key(ln)
            row = rows.setdefault(key, {"category": ln["category"], "item": ln["item"], "spec": ln["spec"],
                                        "unit": ln["unit"], "qty": [0] * n})
            row["qty"][idx] += ln["qty"]
    out = []
    for row in rows.values():
        q = row["qty"]
        present = [x > 0 for x in q]
        if all(present) and len(set(q)) == 1:
            status = "same"
        elif all(present):
            status = "qty"
        else:
            status = "only"
        out.append({**row, "status": status})
    order = {"same": 2, "qty": 1, "only": 0}
    out.sort(key=lambda r: (r["category"], order[r["status"]], r["item"], r["spec"]))
    stats = {
        "total": len(out),
        "same": sum(1 for r in out if r["status"] == "same"),
        "qty": sum(1 for r in out if r["status"] == "qty"),
        "only": sum(1 for r in out if r["status"] == "only"),
    }
    return {"rows": out, "stats": stats}


def chat_context(items: list[dict[str, Any]], table: dict[str, Any]) -> dict[str, Any]:
    """Compact facts for the compare chat (the model quotes these, it does not compute them).
    Each SLD is one uploaded drawing; it may hold many panels."""
    n = _n_slds(items)
    slds = []
    for i in range(n):
        panels = [it for it in items if it.get("sld_index", 0) == i]
        slds.append({
            "sld": f"SLD {i + 1}",
            "file": panels[0]["name"].split(" · ")[0] if panels else "",
            "panels": [{"panel": p["name"], **p["summary"]} for p in panels],
        })
    return {
        "note": "Each uploaded file is a whole SLD drawing (all pages) or a BOM sheet (source 'bom', no drawing). "
                "Compare file against file, not panels within one SLD.",
        "slds": slds,
        "bom_differences": [r for r in table["rows"] if r["status"] != "same"][:300],
        "bom_same_count": table["stats"]["same"],
        "sld_data": [{"sld": f"SLD {it.get('sld_index', 0) + 1}", "panel": it["name"], **it["sld"]}
                     for it in items if it.get("sld")][:40],
    }
