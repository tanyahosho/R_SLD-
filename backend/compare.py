"""Compare several SLDs: read each upload (JSON, image or PDF) into an SLD, build its BOM,
then line the BOMs up side by side. Drawings are read without AI (PDF text, else free OCR);
numbers come from code. The LLM only answers chat questions about the comparison."""
from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from pydantic import ValidationError

import llm
import ocr_reader
import pdf_reader
from bom_engine import MAIN, bom_counts, build_bom
from other import other_details
from schema import SLD, IncomerParams

MAX_FILES = 6          # whole SLDs (one uploaded file = one SLD, however many pages/panels)
MAX_PANELS = 200       # panels across all uploaded SLDs
MAX_BYTES = 30 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
PDF_TYPE = "application/pdf"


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
                notes[:1] = [notes[0].replace("Read from the PDF text", "Read by OCR (no AI)")] if notes else []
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
    raise CompareError("Upload a JSON, JPG, PNG, WEBP or PDF file.")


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
    rows: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for it in items:
        idx = it.get("sld_index", 0)
        for ln in it["bom"]:
            key = (ln["category"], ln["item"], ln["spec"], ln["unit"])
            row = rows.setdefault(key, {"category": key[0], "item": key[1], "spec": key[2], "unit": key[3],
                                        "qty": [0] * n})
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
        "note": "Each SLD is a whole drawing (all pages). Compare SLD against SLD, not panels within one SLD.",
        "slds": slds,
        "bom_differences": [r for r in table["rows"] if r["status"] != "same"][:300],
        "bom_same_count": table["stats"]["same"],
        "sld_data": [{"sld": f"SLD {it.get('sld_index', 0) + 1}", "panel": it["name"], **it["sld"]} for it in items][:40],
    }
