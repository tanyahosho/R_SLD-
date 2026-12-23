"""Read SLD text from pictures (image PDFs, JPG, PNG) with free, offline OCR. No AI, no API key.

Pages are rendered with pypdfium2, cut into overlapping tiles (OCR shrinks big images, which
would make small drawing text unreadable), read with RapidOCR (Apache-2.0, ONNX runtime), and
turned into positioned words. pdf_reader then reads those words with the same rules it uses for
CAD text, so the result is the same kind of SLD.

OCR quality depends on the picture: a sharp scan / export (text about 20 px tall or more) reads
well; a blurry, heavily compressed one may give no breakers.
"""
from __future__ import annotations

import io
import os
from concurrent.futures import ThreadPoolExecutor
import logging
import re
import threading
from typing import Any

log = logging.getLogger("reverse_sld")

TILE = 1600                  # px; RapidOCR shrinks images above ~2000 px
OVERLAP = 160                # px; text cut by one tile edge is whole in the next tile
MIN_DPI, MAX_DPI = 200, 300   # pictures (scans, image exports)
VECTOR_DPI = 600             # vector pages: text drawn as lines, or broken fonts
MAX_SIDE = 9000              # px per page side, keeps time and memory in check
MAX_OCR_PAGES = 4
MIN_INK = 0.002              # tiles with less dark pixels than this are blank: skipped

_engine: Any = None
_lock = threading.Lock()


class OcrUnavailable(RuntimeError):
    """The OCR packages are not installed."""


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        import pypdfium2  # noqa: F401
    except ImportError:
        return False
    return True


def _get_engine() -> Any:
    global _engine
    with _lock:
        if _engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise OcrUnavailable("Free OCR is not installed. Run: pip install rapidocr_onnxruntime") from exc
            _engine = RapidOCR(use_angle_cls=False)  # drawing text is upright; the angle step costs ~30%
        return _engine


# ------------------------------------------------------------------ OCR text clean-up

def _fix(text: str) -> str:
    """Common OCR slips in drawing text: O/0, I/l/1 inside numbers, glued words like '630AHD'."""
    t = text.upper().strip()
    t = re.sub(r"(?<=\d)[O](?=[\dA/])", "0", t)
    t = re.sub(r"(?<=[\d/])[O](?=\d)", "0", t)
    t = re.sub(r"\b[O](?=\d)", "0", t)
    t = re.sub(r"(?<=\d)[IL|](?=\d)", "1", t)
    t = re.sub(r"(?<=\d)AF[I|L1](?=\s|$)", "AF/", t)              # 63AF/ read as 63AFI
    t = re.sub(r"(\d)A(?=(?!F|T\b|T\s|MP)[A-Z]{2,})", r"\1A ", t)  # 630AHD COPPER -> 630A HD COPPER
    t = re.sub(r"^[3B](?=ZCT\b)", "", t)                            # CT symbol '3' glued to ZCT
    return t


# ------------------------------------------------------------------ images

def _ocr_image(img: Any) -> list[dict[str, Any]]:
    """PIL image -> words with pixel positions (top-left origin), from overlapping tiles."""
    import numpy as np
    engine = _get_engine()
    gray = img.convert("L")
    rgb = img.convert("RGB")
    w, h = rgb.size
    words: list[dict[str, Any]] = []
    step = TILE - OVERLAP
    boxes = []
    for y0 in range(0, max(h - OVERLAP, 1), step):
        for x0 in range(0, max(w - OVERLAP, 1), step):
            box = (x0, y0, min(x0 + TILE, w), min(y0 + TILE, h))
            if (np.asarray(gray.crop(box)) < 128).mean() >= MIN_INK:
                boxes.append(box)
    # two tiles at a time: the engine leaves cores idle on one tile, so this nearly halves the time
    with ThreadPoolExecutor(max_workers=min(2, os.cpu_count() or 1)) as pool:
        results = list(pool.map(lambda b: engine(np.asarray(rgb.crop(b)))[0], boxes))
    for (x0, y0, _, _), res in zip(boxes, results):
        for quad, text, score in res or []:
            if float(score) < 0.45 or not str(text).strip():
                continue
            xs = [p[0] for p in quad]
            ys = [p[1] for p in quad]
            bw, bh = max(xs) - min(xs), max(ys) - min(ys)
            if bh > 1.5 * bw and len(text) > 2:
                continue  # vertical text (cable sizes along feeder lines): not used
            words.append({"text": _fix(str(text)), "x0": x0 + min(xs), "x1": x0 + max(xs),
                          "top": y0 + min(ys), "bottom": y0 + max(ys), "size": bh * 0.8})
    return _dedupe(words)


def _dedupe(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same text read twice in the overlap of two tiles: keep the longer reading."""
    words.sort(key=lambda w: -(w["x1"] - w["x0"]))
    kept: list[dict[str, Any]] = []
    for w in words:
        cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
        if any(k["x0"] - 2 <= cx <= k["x1"] + 2 and k["top"] - 2 <= cy <= k["bottom"] + 2 for k in kept):
            continue
        kept.append(w)
    return kept


def _render_scale(page: Any) -> float:
    """Pixels per PDF point: the embedded picture's own resolution, within 200-300 dpi."""
    import pypdfium2 as pdfium
    pw, ph = page.get_size()
    raster = 0.0  # px per point of a picture that covers most of the page (a scan / image export)
    try:
        for obj in page.get_objects():
            if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
                left, bottom, right, top = obj.get_pos()
                w_pt, h_pt = abs(right - left), abs(top - bottom)
                if w_pt * h_pt >= 0.5 * pw * ph and w_pt > 0:
                    px_w, _ = obj.get_px_size()
                    raster = max(raster, px_w / w_pt)
    except Exception:  # odd image objects: treat the page as a vector drawing
        raster = 0.0
    if raster:
        # A picture: its own resolution is all the detail there is (more pixels add nothing)
        scale = min(max(raster, MIN_DPI / 72), MAX_DPI / 72)
    else:
        # A vector drawing (possibly a big drawing shrunk onto a small page): render it large
        scale = max(MIN_DPI / 72, min(VECTOR_DPI / 72, MAX_SIDE / max(pw, ph)))
    return min(scale, MAX_SIDE / max(pw, ph))


def pdf_pages(data: bytes) -> tuple[list[list[dict[str, Any]]], dict[str, str]]:
    """Image PDF -> OCR words per page (in PDF points, like pdfplumber) and the page size meta."""
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("The PDF could not be opened for OCR.") from exc
    pages: list[list[dict[str, Any]]] = []
    sizes: list[tuple[float, float]] = []
    meta: dict[str, Any] = {"size": "A3", "orientation": "landscape"}
    total = len(doc)
    try:
        for i in range(min(total, MAX_OCR_PAGES)):
            page = doc[i]
            pw, ph = page.get_size()
            if i == 0:
                long_side = max(pw, ph)
                size = min({"A4": 842, "A3": 1191, "A2": 1684}.items(), key=lambda kv: abs(kv[1] - long_side))[0]
                meta = {"size": size, "orientation": "landscape" if pw >= ph else "portrait"}
            sizes.append((float(pw), float(ph)))
            scale = _render_scale(page)
            img = page.render(scale=scale).to_pil()
            words = _ocr_image(img)
            for w in words:  # pixels -> points, so sizes compare like CAD text
                for k in ("x0", "x1", "top", "bottom", "size"):
                    w[k] = w[k] / scale
            pages.append(words)
    finally:
        doc.close()
    meta["_sizes"] = sizes
    meta["_total_pages"] = total
    return pages, meta


def image_pages(data: bytes) -> tuple[list[list[dict[str, Any]]], dict[str, str]]:
    """JPG / PNG / WEBP -> OCR words (one page). Small pictures are enlarged first."""
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise ValueError("The image could not be opened.") from exc
    if max(img.size) < 2500:
        k = 2500 / max(img.size)
        img = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    words = _ocr_image(img)
    meta: dict[str, Any] = {"size": "A3", "orientation": "landscape" if img.width >= img.height else "portrait",
                            "_sizes": [(float(img.width), float(img.height))]}
    return [words], meta
