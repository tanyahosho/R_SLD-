"""Edit an uploaded SLD PDF in place: find symbols / text, preview changes, apply, undo, download.

Free and open source: PyMuPDF (AGPL-3.0) for reading and writing the PDF, RapidOCR (Apache-2.0)
for pages that have no text layer. No AI is needed here; pdf_commands.py reads the prompt.

Geometry: everything inside this module uses PyMuPDF's *unrotated* page coordinates (what
get_text / get_drawings return and what redaction / insert_text expect). The browser only ever
sees fractions (0..1) of the page as it is displayed (rotation applied), see _to_view / _from_view.

Each uploaded file is a folder in backend/pdf_edits/<id>/ with v0.pdf (the upload), v1.pdf ... and
meta.json. Undo / redo move between versions; a new edit after an undo drops the redo versions.
"""
from __future__ import annotations

import json
import logging
import math
import re
import shutil
import statistics
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf

import pdf_symbols
import registry
from pdf_commands import SYMBOLS, Command, Target, symbol

log = logging.getLogger("reverse_sld")

STORE = Path(__file__).parent / "pdf_edits"
MAX_BYTES = 80 * 1024 * 1024
MAX_PAGES_SEARCH = 120
MAX_VERSIONS = 40
MAX_CHANGES = 400
KEEP_DAYS = 7
PLAN_TTL_S = 3 * 3600
FONT = "helv"                      # Helvetica: built into every PDF reader, nothing to embed
WHITE = (1, 1, 1)

_lock = threading.RLock()
_plans: dict[str, dict[str, Any]] = {}
_cache: dict[tuple[str, int, int], dict[str, Any]] = {}   # (doc, version, page) -> words/spans/paths
_ocr: dict[tuple[str, int, int], tuple[list[Any], list[Any]]] = {}   # (doc, version, page) -> OCR words, spans
_ocr_busy: dict[tuple[str, int, int], threading.Lock] = {}
_ocr_pages: dict[str, set[int]] = {}


class EditError(ValueError):
    """Message is shown to the user as is."""


# ------------------------------------------------------------------ storage

def _dir(doc_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", doc_id or ""):
        raise EditError("This file id is not valid. Upload the PDF again.")
    d = STORE / doc_id
    if not (d / "meta.json").exists():
        raise EditError("This PDF is no longer on the server. Upload it again.")
    return d


def _meta(doc_id: str) -> dict[str, Any]:
    return json.loads((_dir(doc_id) / "meta.json").read_text(encoding="utf-8"))


def _save_meta(doc_id: str, meta: dict[str, Any]) -> None:
    p = _dir(doc_id) / "meta.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def pdf_path(doc_id: str, version: int | None = None) -> Path:
    meta = _meta(doc_id)
    v = meta["current"] if version is None else version
    if not any(x["n"] == v for x in meta["versions"]):
        raise EditError("That version does not exist.")
    return _dir(doc_id) / f"v{v}.pdf"


def _cleanup() -> None:
    if not STORE.exists():
        return
    limit = time.time() - KEEP_DAYS * 86400
    for d in STORE.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < limit:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def open_file(name: str, data: bytes) -> dict[str, Any]:
    """Store an uploaded PDF (or a JPG / PNG, turned into a one-page PDF) as version 0."""
    if not data:
        raise EditError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise EditError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    low = name.lower()
    try:
        if low.endswith(".pdf") or data[:5] == b"%PDF-":
            doc = pymupdf.open(stream=data, filetype="pdf")
        elif low.endswith((".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")):
            img = pymupdf.open(stream=data, filetype=low.rsplit(".", 1)[-1])
            doc = pymupdf.open("pdf", img.convert_to_pdf())
            img.close()
        else:
            raise EditError("Upload a PDF file (a JPG or PNG drawing also works).")
    except EditError:
        raise
    except Exception as exc:
        raise EditError("The file could not be opened. It may be damaged or not a PDF.") from exc
    try:
        if doc.needs_pass:
            raise EditError("This PDF is password protected. Remove the password and upload it again.")
        if doc.page_count == 0:
            raise EditError("This PDF has no pages.")
        _cleanup()
        doc_id = uuid.uuid4().hex
        d = STORE / doc_id
        d.mkdir(parents=True)
        doc.save(d / "v0.pdf", garbage=1, deflate=True)
        ocr_pages = [p.number for p in doc if not _has_text(p)]
    finally:
        doc.close()
    meta = {"name": Path(name).name or "drawing.pdf", "current": 0, "ocr_pages": ocr_pages,
            "versions": [{"n": 0, "label": "Uploaded", "prompt": "", "changes": 0, "at": _now()}]}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    if ocr_pages:
        _prewarm(doc_id, ocr_pages[:4])
    return info(doc_id)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def info(doc_id: str) -> dict[str, Any]:
    meta = _meta(doc_id)
    cur = meta["current"]
    with pymupdf.open(pdf_path(doc_id)) as doc:
        ocr = set(meta.get("ocr_pages", []))
        pages = [{"w": round(p.rect.width, 2), "h": round(p.rect.height, 2), "ocr": p.number in ocr} for p in doc]
    ns = [v["n"] for v in meta["versions"]]
    return {
        "id": doc_id, "name": meta["name"], "current": cur, "versions": meta["versions"], "pages": pages,
        "can_undo": cur != ns[0], "can_redo": cur != ns[-1],
    }


def _has_text(page: pymupdf.Page) -> bool:
    return bool(page.get_text("text").strip())


def goto(doc_id: str, version: int) -> dict[str, Any]:
    with _lock:
        meta = _meta(doc_id)
        if not any(v["n"] == version for v in meta["versions"]):
            raise EditError("That version does not exist.")
        meta["current"] = version
        _save_meta(doc_id, meta)
    return info(doc_id)


def step(doc_id: str, delta: int) -> dict[str, Any]:
    meta = _meta(doc_id)
    ns = [v["n"] for v in meta["versions"]]
    i = ns.index(meta["current"]) + delta
    if not 0 <= i < len(ns):
        raise EditError("Nothing to undo." if delta < 0 else "Nothing to redo.")
    return goto(doc_id, ns[i])


# ------------------------------------------------------------------ view <-> page coordinates

def _to_view(page: pymupdf.Page, r: pymupdf.Rect) -> list[float]:
    v = pymupdf.Rect(r) * page.rotation_matrix
    v.normalize()
    w, h = page.rect.width, page.rect.height
    return [round(v.x0 / w, 5), round(v.y0 / h, 5), round(v.x1 / w, 5), round(v.y1 / h, 5)]


def _from_view(page: pymupdf.Page, box: list[float]) -> pymupdf.Rect:
    w, h = page.rect.width, page.rect.height
    r = pymupdf.Rect(box[0] * w, box[1] * h, box[2] * w, box[3] * h) * page.derotation_matrix
    r.normalize()
    return r


def _view_dir(page: pymupdf.Page, dx: float, dy: float) -> tuple[float, float]:
    """A direction as seen on screen -> the same direction in unrotated page space."""
    m = page.derotation_matrix
    p = pymupdf.Point(dx, dy) * m - pymupdf.Point(0, 0) * m
    return (round(p.x), round(p.y))


def _rotate_of(d: tuple[float, float]) -> int:
    """Text direction (unrotated, y down) -> insert_text rotate (counter-clockwise degrees)."""
    deg = math.degrees(math.atan2(-d[1], d[0]))
    return int(round(deg / 90.0) * 90) % 360


# ------------------------------------------------------------------ page content (cached)

@dataclass
class Span:
    text: str
    rect: pymupdf.Rect
    size: float
    color: tuple[float, float, float]
    origin: pymupdf.Point
    dir: tuple[float, float]


@dataclass
class Shape:
    rect: pymupdf.Rect
    kind: str                       # circle | rect
    color: tuple[float, float, float] = (0, 0, 0)
    width: float = 0.5
    lines: bool = False             # a box drawn as 4 separate lines (erase with a tight margin)


@dataclass
class Hit:
    page: int
    rect: pymupdf.Rect              # what is highlighted / removed
    word: pymupdf.Rect              # the text itself
    text: str
    span: Span | None = None
    shape: Shape | None = None
    rotate: int = 0
    size: float = 8.0
    color: tuple[float, float, float] = (0, 0, 0)
    extra_words: list[pymupdf.Rect] = field(default_factory=list)   # more of its own text (L1 L2 L3)


def _rgb(c: Any) -> tuple[float, float, float]:
    if isinstance(c, int):
        return tuple(x / 255 for x in pymupdf.sRGB_to_rgb(c))  # type: ignore[return-value]
    if isinstance(c, (list, tuple)) and len(c) == 3:
        return (float(c[0]), float(c[1]), float(c[2]))
    return (0.0, 0.0, 0.0)


def _content(doc_id: str, version: int, doc: pymupdf.Document, pno: int) -> dict[str, Any]:
    key = (doc_id, version, pno)
    with _lock:
        if key in _cache:
            return _cache[key]
    page = doc[pno]
    spans: list[Span] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            d = (round(line["dir"][0]), round(line["dir"][1]))
            for s in line["spans"]:
                if s["text"].strip():
                    spans.append(Span(s["text"], pymupdf.Rect(s["bbox"]), s["size"], _rgb(s["color"]),
                                      pymupdf.Point(s["origin"]), d))
    words = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")]
    hidden = _hidden_text(page)
    if hidden:
        # text painted over by a filled shape drawn after it is not on the drawing any more: never find it
        def seen(r: pymupdf.Rect) -> bool:
            c = (r.tl + r.br) / 2
            return not any(h.contains(c) for h in hidden)
        spans = [sp for sp in spans if seen(sp.rect)]
        words = [(r, t) for r, t in words if seen(r)]
    source = "text"
    if pno in _needs_ocr(doc_id):
        ow, osp = _ocr_for(doc_id, version, page)
        words += ow
        spans += osp
        source = "ocr"
    data = {"spans": spans, "words": words, "paths": None, "source": source,
            "scan": source != "text" and bool(page.get_images()) and not page.get_drawings()}
    with _lock:
        if len(_cache) > 400:
            _cache.clear()
        _cache[key] = data
    return data


def _hidden_text(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Boxes of letters that a filled shape drawn later covers (an old edit's white box over its text)."""
    import numpy as np
    fills = [(*d["rect"], d["seqno"]) for d in page.get_drawings()
             if d.get("fill") is not None and d.get("fill_opacity", 1) > 0.9]
    if not fills:
        return []
    f = np.array(fills, dtype=float)
    out = []
    for sp in page.get_texttrace():
        x0, y0, x1, y1 = sp["bbox"]
        later = f[(f[:, 4] > sp["seqno"]) & (f[:, 0] < x1) & (f[:, 2] > x0) & (f[:, 1] < y1) & (f[:, 3] > y0)]
        if not len(later):
            continue
        for ch in sp["chars"]:
            r = pymupdf.Rect(ch[3])
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            area = (later[:, 2] - later[:, 0]) * (later[:, 3] - later[:, 1])
            if np.any((later[:, 0] <= cx) & (later[:, 2] >= cx) & (later[:, 1] <= cy) & (later[:, 3] >= cy)
                      & (area < 400 * max(abs(r), 1.0))):
                out.append(r)
    return out


def _needs_ocr(doc_id: str) -> set[int]:
    """Pages that had no text layer in the upload: their words come from OCR in every version."""
    if doc_id not in _ocr_pages:
        _ocr_pages[doc_id] = set(_meta(doc_id).get("ocr_pages", []))
    return _ocr_pages[doc_id]


def _ocr_for(doc_id: str, version: int, page: pymupdf.Page) -> tuple[list[Any], list[Any]]:
    key = (doc_id, version, page.number)
    with _lock:
        busy = _ocr_busy.setdefault(key, threading.Lock())
    with busy:  # the upload's background read may be running for this page right now
        if key not in _ocr:
            got = _ocr_load(doc_id, version, page.number)
            if got is None:
                words, spans = _ocr_words(page)
                cw, cs = _ocr_circles(page, words)
                got = (words + cw, spans + cs)
                _ocr_save(doc_id, version, page.number, got)
            _ocr[key] = got
    return _ocr[key]


def _ocr_file(doc_id: str, version: int, pno: int) -> Path:
    return _dir(doc_id) / "ocr" / f"v{version}_p{pno}.json"


def _ocr_save(doc_id: str, version: int, pno: int, got: tuple[list[Any], list[Any]]) -> None:
    """OCR is slow: keep what it read on disk, so a restart or a reopened file never reads the page again."""
    words, spans = got
    data = {"words": [[list(r), t] for r, t in words],
            "spans": [[sp.text, list(sp.rect), sp.size, list(sp.color), list(sp.origin), list(sp.dir)] for sp in spans]}
    try:
        f = _ocr_file(doc_id, version, pno)
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        log.warning("could not save OCR words", exc_info=True)


def _ocr_load(doc_id: str, version: int, pno: int) -> tuple[list[Any], list[Any]] | None:
    try:
        data = json.loads(_ocr_file(doc_id, version, pno).read_text(encoding="utf-8"))
        return ([(pymupdf.Rect(r), t) for r, t in data["words"]],
                [Span(t, pymupdf.Rect(r), sz, tuple(c), pymupdf.Point(o), tuple(d))
                 for t, r, sz, c, o, d in data["spans"]])
    except (OSError, ValueError, KeyError, TypeError):
        return None


MAX_CIRCLES = 400


def _ocr_circles(page: pymupdf.Page, words: list[tuple[pymupdf.Rect, str]]) -> tuple[list[Any], list[Span]]:
    """Page OCR skips a lone letter in a circle (meters). Read each empty-looking small circle on
    its own with the recognizer only. Only the known meter letters are kept."""
    import unicodedata
    try:
        import numpy as np
        import ocr_reader
        from PIL import Image, ImageFilter
        engine = ocr_reader._get_engine()
    except Exception:
        return [], []
    known = {t.upper(): t for _, toks, _ in SYMBOLS.values() for t in toks}
    out_w: list[tuple[pymupdf.Rect, str]] = []
    out_s: list[Span] = []
    seen: list[pymupdf.Rect] = []
    d = _view_dir(page, 1, 0)
    rings: list[pymupdf.Rect] = []
    for x in page.get_drawings():
        r = pymupdf.Rect(x["rect"])
        if not (5 <= r.width <= 60 and 0.8 <= r.width / max(r.height, 0.01) <= 1.25):
            continue
        if len(x["items"]) < 8 and not any(i[0] == "c" for i in x["items"]):
            continue
        rings.append(r)
    if not rings and page.get_images():
        rings = _raster_circles(page)   # a scan: the circles are pixels, not drawings
    for r in rings:
        if len(seen) >= MAX_CIRCLES:
            break
        c = (r.tl + r.br) / 2
        # already read by the page OCR: a meter letter on the centre, or a word inside the ring. A long
        # word whose loose OCR box only spills over the ring ("0-500V" beside a V) does not count.
        big = r + (-0.2 * r.width, -0.2 * r.height, 0.2 * r.width, 0.2 * r.height)
        if any(w.contains(c) and (t.strip(" .,:;()").upper() in known or big.contains(w)) for w, t in words) \
                or any(abs(s_.tl - r.tl) < 1 for s_ in seen):
            continue
        seen.append(r)

        def look(shrink: float, height: int, widen: float, bold: bool) -> Any:
            inner = r + (r.width * shrink, r.height * shrink, -r.width * shrink, -r.height * shrink)
            zoom = height / inner.height
            pix = page.get_pixmap(clip=inner * page.rotation_matrix, matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            rgb = np.asarray(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            # darkest channel: coloured CAD ink (cyan, yellow) is light in plain grey but is still ink
            img = Image.fromarray(rgb.min(axis=2).astype(np.uint8))
            if (np.asarray(img) < 128).mean() < 0.01:
                return None  # an empty circle
            if widen != 1.0:  # narrow CAD letters (a lone V) read better a little wider
                img = img.resize((max(1, int(img.width * widen)), img.height))
            if bold:
                img = img.filter(ImageFilter.MinFilter(3))  # thin CAD strokes read better a little bolder
            pad = Image.new("L", (img.width + 30, img.height + 12), 255)
            pad.paste(img, (15, 6))
            return np.asarray(pad.convert("RGB"))

        def token_of(res: Any) -> tuple[str | None, float]:
            text = unicodedata.normalize("NFKC", str(res[0])).strip(" .,:;()'\"`")
            text = {"√": "V"}.get(text, text)   # a lone V is often read as a root sign
            return known.get(text.upper()), float(res[1])

        try:
            first = look(0.17, 48, 1.0, True)
            if first is None:
                continue
            res, _ = engine.text_recognizer([first])
            token, score = token_of(res[0]) if res else (None, 0.0)
            if token is None or score < 0.3:
                # second look: a few crops / widths at once; a letter read by most of them is kept
                imgs = [look(*v) for v in ((0.26, 24, 1.6, False), (0.26, 32, 1.6, False), (0.26, 48, 1.6, False),
                                           (0.2, 48, 1.6, False), (0.26, 40, 1.3, False), (0.26, 32, 2.0, False))]
                res, _ = engine.text_recognizer([i for i in imgs if i is not None])
                votes: dict[str, list[float]] = {}
                for one in res or []:
                    tk, sc = token_of(one)
                    if tk is not None and sc >= 0.08:
                        votes.setdefault(tk, []).append(sc)
                if token is not None:   # the first look counts as one vote
                    votes.setdefault(token, []).append(score)
                token, score = None, 0.0
                if votes:
                    tk, scs = max(votes.items(), key=lambda kv: (len(kv[1]), max(kv[1])))
                    # most looks agree, and either one of them is sure or the meter's range is written
                    # beside it ("0-500V" next to a V)
                    if len(scs) >= 3 and len(scs) > len(res or []) // 2 and (
                            max(scs) >= 0.4 or _range_beside(r, tk, words)):
                        token, score = tk, max(scs)
        except Exception:
            continue
        if token is None:
            continue
        rad = 0.3 * min(r.width, r.height)
        wr = pymupdf.Rect(c.x - rad, c.y - rad, c.x + rad, c.y + rad)
        out_w.append((wr, token))
        size = 2.0 * rad  # cap height ~ 0.45 of the circle, like the drawn letters
        origin = pymupdf.Point(*(_centered_text(wr, token, size, (0, 0, 0), _rotate_of(d))["origin"]))
        out_s.append(Span(token, wr, size, (0, 0, 0), origin, d))
    return out_w, out_s


RANGE_RE = re.compile(r"^\(?\d+(?:\.\d+)?\s*[-–~]\s*\d+(?:\.\d+)?\s*(K?V|A|HZ)\)?$", re.I)
RANGE_UNIT = {"A": "A", "V": "V", "KV": "V", "HZ": "HZ"}


def _range_beside(ring: pymupdf.Rect, token: str, words: list[tuple[pymupdf.Rect, str]]) -> bool:
    """A meter's scale is written next to it: '0-500V' beside a V circle, '0-200A' beside an A."""
    unit = token.upper()
    reach = 4 * max(ring.width, ring.height)
    c = (ring.tl + ring.br) / 2
    for w, text in words:
        m = RANGE_RE.match(text.strip())
        if not m or RANGE_UNIT.get(m.group(1).upper()) != unit:
            continue
        wc = (w.tl + w.br) / 2
        if abs(wc.x - c.x) <= reach + w.width / 2 and abs(wc.y - c.y) <= reach + w.height / 2:
            return True
    return False


RASTER_ZOOM = 2.0            # page render for circle search: ~144 dpi, a meter circle ~ 30-40 px across
RASTER_MIN_R = 3.5           # page points; smaller rings on a scan are dots, terminals, lamp heads


def _raster_circles(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Small round outlines on a scanned page (meter circles), as page rects. OpenCV proposes
    circles; a candidate is kept only when ink runs all round it and the bands just inside and
    just outside are mostly clear, so letters like 'O', wire bends and lamp crosses drop out."""
    try:
        import cv2
        import numpy as np
    except Exception:
        return []
    z = RASTER_ZOOM
    pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
    ink = (a.min(axis=2) < 150).astype(np.uint8)   # darkest channel: cyan / yellow lines count too
    H, W = ink.shape
    found = cv2.HoughCircles(cv2.GaussianBlur(ink * 255, (3, 3), 0), cv2.HOUGH_GRADIENT, dp=1, minDist=8,
                             param1=100, param2=14, minRadius=int(RASTER_MIN_R * z), maxRadius=int(30 * z))
    if found is None:
        return []
    dil = cv2.dilate(ink, np.ones((3, 3), np.uint8))   # 1 px slack for scan wobble
    ang = np.linspace(0, 2 * np.pi, 72, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)

    def cover(m: Any, x: Any, y: Any, r: Any) -> Any:   # share of the ring that is ink, for many at once
        xs = np.rint(x[:, None] + r[:, None] * ca).astype(int)
        ys = np.rint(y[:, None] + r[:, None] * sa).astype(int)
        inside = (xs >= 0) & (ys >= 0) & (xs < W) & (ys < H)
        v = m[np.clip(ys, 0, H - 1), np.clip(xs, 0, W - 1)] * inside
        return np.where(inside.all(axis=1), v.mean(axis=1), 0.0)

    x, y, r = found[0][:, 0], found[0][:, 1], found[0][:, 2]
    keep = cover(dil, x, y, r) >= 0.7            # cheap first pass
    x, y, r = x[keep], y[keep], r[keep]
    if not len(x):
        return []
    # refine each survivor: small shifts of centre and radius, best ring wins
    best_c = np.zeros(len(x))
    best = np.stack([x, y, r], axis=1)
    for dr in np.arange(-2.0, 2.5, 0.5):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                c = cover(dil, x + dx, y + dy, r + dr)
                better = c > best_c
                best_c = np.where(better, c, best_c)
                best[better] = np.stack([x + dx, y + dy, r + dr], axis=1)[better]
    ok = best_c >= 0.9
    best, best_c = best[ok], best_c[ok]
    if not len(best):
        return []
    bx, by, br = best[:, 0], best[:, 1], best[:, 2]
    clear = (cover(ink, bx, by, br * 0.78) <= 0.25) & (cover(ink, bx, by, br * 1.3) <= 0.25)
    out: list[pymupdf.Rect] = []
    taken: list[tuple[float, float, float]] = []
    for i in np.argsort(-best_c):
        if not clear[i]:
            continue
        cx, cy, rr = float(bx[i]), float(by[i]), float(br[i])
        if any(abs(cx - p) < max(rr, q) and abs(cy - s) < max(rr, q) for p, s, q in taken):
            continue
        taken.append((cx, cy, rr))
        # rendered pixels -> page space (the render follows the page's rotation)
        rv = pymupdf.Rect((cx - rr) / z, (cy - rr) / z, (cx + rr) / z, (cy + rr) / z) * page.derotation_matrix
        rv.normalize()
        out.append(rv)
    return out


def _prewarm(doc_id: str, pages: list[int]) -> None:
    """Start OCR of text-less pages right after upload, so the first prompt does not wait as long."""
    def run() -> None:
        try:
            with pymupdf.open(pdf_path(doc_id, 0)) as doc:
                for pno in pages:
                    _ocr_for(doc_id, 0, doc[pno])
        except Exception:
            log.exception("background OCR failed")
    threading.Thread(target=run, daemon=True).start()


def _carry_ocr(doc_id: str, old: int, new: int, changes: list[Change]) -> None:
    """OCR is slow: give the new version the old version's OCR words, minus the ones erased now."""
    gone: dict[int, list[pymupdf.Rect]] = {}
    for c in changes:
        for o in c.ops:
            if o["op"] == "redact":
                gone.setdefault(c.page, []).append(pymupdf.Rect(o["rect"]))
    for pno in _needs_ocr(doc_id):      # after a restart the old version's words are on disk only
        if (doc_id, old, pno) not in _ocr:
            got = _ocr_load(doc_id, old, pno)
            if got is not None:
                with _lock:
                    _ocr[(doc_id, old, pno)] = got
    with _lock:
        for (d, v, pno), (words, spans) in list(_ocr.items()):
            if d != doc_id or v != old:
                continue
            cut = gone.get(pno, [])
            keep = lambda r: not any(r.intersects(g) for g in cut)  # noqa: E731
            _ocr[(d, new, pno)] = ([w for w in words if keep(w[0])], [sp for sp in spans if keep(sp.rect)])
            _ocr_save(d, new, pno, _ocr[(d, new, pno)])


def _paths(doc_id: str, version: int, doc: pymupdf.Document, pno: int) -> list[dict[str, Any]]:
    data = _content(doc_id, version, doc, pno)
    if data["paths"] is None:
        out = []
        for p in doc[pno].get_drawings():
            col, fill = p.get("color"), p.get("fill")
            if (col is None or min(col) > 0.95) and (fill is None or min(fill) > 0.95):
                continue          # white on white: an old edit's eraser, not part of the drawing
            r = pymupdf.Rect(p["rect"])
            if r.width < 0.3 or r.height < 0.3:  # straight wires: give them a body, or they never "intersect"
                r = r + (-0.3, -0.3, 0.3, 0.3)
            pts = []
            for it in p["items"]:
                if it[0] in ("l", "c"):
                    pts += [pymupdf.Point(it[1]), pymupdf.Point(it[-1])]
                elif it[0] == "re":
                    rr = pymupdf.Rect(it[1])
                    pts += [rr.tl, rr.br]
            out.append({"rect": r, "n": len(p["items"]), "re": any(it[0] in ("re", "qu") for it in p["items"]),
                        "curve": any(it[0] == "c" for it in p["items"]), "filled": p.get("fill") is not None and sum(p["fill"]) < 2.7,   # dark fill
                        "pts": pts, "color": p.get("color"), "width": p.get("width") or 0.5})
        data["paths"] = out
    return data["paths"]


def _ocr_words(page: pymupdf.Page) -> tuple[list[tuple[pymupdf.Rect, str]], list[Span]]:
    """Pages without a text layer (scans, text drawn as lines): free offline OCR."""
    try:
        import ocr_reader
        from PIL import Image
        if not ocr_reader.available():
            return [], []
        scale = max(2.0, min(4.0, 6000 / max(page.rect.width, page.rect.height)))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        raw = ocr_reader._ocr_image(img)
    except Exception:  # OCR is a best effort; text search then finds nothing on this page
        log.exception("OCR failed")
        return [], []
    d = _view_dir(page, 1, 0)
    words: list[tuple[pymupdf.Rect, str]] = []
    spans: list[Span] = []
    w_, h_ = page.rect.width, page.rect.height
    for w in raw:
        box = [w["x0"] / scale / w_, w["top"] / scale / h_, w["x1"] / scale / w_, w["bottom"] / scale / h_]
        r = _from_view(page, box)
        hgt = (w["bottom"] - w["top"]) / scale
        origin = pymupdf.Point(w["x0"] / scale, w["bottom"] / scale - 0.18 * hgt) * page.derotation_matrix
        spans.append(Span(w["text"], r, hgt * 0.85, (0, 0, 0), origin, d))
        # one OCR line -> words, each getting its share of the line by character count
        text = w["text"]
        n = max(len(text), 1)
        for m in re.finditer(r"\S+", text):
            a, b = m.start() / n, m.end() / n
            x0 = w["x0"] + (w["x1"] - w["x0"]) * a
            x1 = w["x0"] + (w["x1"] - w["x0"]) * b
            words.append((_from_view(page, [x0 / scale / w_, box[1], x1 / scale / w_, box[3]]), m.group()))
    return words, spans


# ------------------------------------------------------------------ finding things

def _enclosure(word: pymupdf.Rect, paths: list[dict[str, Any]], strict: bool = False) -> Shape | None:
    """The circle / box drawn around a meter letter: one closed path, or a ring of short pieces.
    strict (OCR words, whose boxes hug the letters): the shape must clearly surround the word, so the
    letter's own strokes are never taken for a circle."""
    c = (word.tl + word.br) / 2
    th = max(min(word.height, word.width * 3), 1.0)
    reach = max(5 * th, 20)
    win = pymupdf.Rect(c.x - reach, c.y - reach, c.x + reach, c.y + reach)
    near = [p for p in paths if p["rect"].intersects(win)]
    best: dict[str, Any] | None = None
    for p in near:
        r = p["rect"]
        if not (r.x0 - 0.5 <= c.x <= r.x1 + 0.5 and r.y0 - 0.5 <= c.y <= r.y1 + 0.5):
            continue
        if r.width < 0.55 * th or r.height < 0.55 * th or r.width > 2 * reach or r.height > 2 * reach:
            continue
        if not 0.45 <= r.width / max(r.height, 0.01) <= 2.2 or (p["n"] < 3 and not p["re"]):
            continue
        if strict and not (r.width >= word.width + 0.3 * word.height and r.height >= 1.3 * word.height):
            continue
        if best is None or r.width * r.height < best["rect"].width * best["rect"].height:
            best = p
    if best is not None:
        kind = "rect" if best["re"] or (best["n"] == 4 and not best.get("curve")) else "circle"
        return Shape(pymupdf.Rect(best["rect"]), kind, _rgb(best["color"]), best["width"])
    lb = _line_box(word, c, near, reach)
    if lb is not None:
        return lb
    # a circle exported as many separate short lines
    pieces = [p for p in near if max(p["rect"].width, p["rect"].height) < 2.5 * th and not p["rect"].intersects(word)]
    if strict:
        th = max(word.height, word.width)
    pts = [(q, p) for p in pieces for q in p["pts"]]
    if len(pts) < 8:
        return None
    dists = sorted(abs(q - c) for q, _ in pts)
    for r in dists:
        if r < 0.45 * th:
            continue
        if r > 3 * th:
            break   # far bigger than a symbol drawn around these letters: scattered line ends, not a ring
        tol = max(0.12 * r, 0.6)
        ring = [(q, p) for q, p in pts if abs(abs(q - c) - r) <= tol]
        sectors = {int(((math.atan2(q.y - c.y, q.x - c.x) + math.pi) / (2 * math.pi)) * 12) % 12 for q, _ in ring}
        if len(ring) >= 8 and len(sectors) >= 9:
            rr = statistics.median(abs(q - c) for q, _ in ring)
            p0 = ring[0][1]
            return Shape(pymupdf.Rect(c.x - rr, c.y - rr, c.x + rr, c.y + rr), "circle", _rgb(p0["color"]), p0["width"])
    return None


def _line_box(word: pymupdf.Rect, c: pymupdf.Point, near: list[dict[str, Any]], reach: float) -> Shape | None:
    """A box drawn as four separate lines around the word (common in CAD exports): a vertical line
    on each side and a horizontal line on top and bottom that meet them."""
    tol = 1.2
    vert = [p for p in near if p["rect"].width < 1.5 and p["rect"].height >= 0.8 * word.height
            and p["rect"].y0 - 0.5 <= c.y <= p["rect"].y1 + 0.5]
    hor = [p["rect"] for p in near if p["rect"].height < 1.5 and p["rect"].width >= 0.8 * word.width]
    left = [p for p in vert if p["rect"].x1 <= word.x0 + 0.3 * word.width and c.x - p["rect"].x1 < reach]
    right = [p for p in vert if p["rect"].x0 >= word.x1 - 0.3 * word.width and p["rect"].x0 - c.x < reach]
    best: tuple[float, pymupdf.Rect, dict[str, Any]] | None = None
    for lp in left:
        for rp in right:
            lr, rr = lp["rect"], rp["rect"]
            box = pymupdf.Rect(lr.x0, max(lr.y0, rr.y0), rr.x1, min(lr.y1, rr.y1))
            if box.height < 0.9 * word.height or not 0.25 <= box.width / box.height <= 4:
                continue
            if box.height > 2.5 * word.height or box.width > max(3 * word.width, 2.5 * word.height):
                continue  # a table cell or a frame, not a symbol drawn around these letters
            top = any(abs(h.y0 - box.y0) <= tol and h.x0 <= box.x0 + tol and h.x1 >= box.x1 - tol for h in hor)
            bottom = any(abs(h.y1 - box.y1) <= tol and h.x0 <= box.x0 + tol and h.x1 >= box.x1 - tol for h in hor)
            if top and bottom and (best is None or abs(box) < best[0]):
                best = (abs(box), box, lp)
    if best is None:
        return None
    return Shape(best[1], "rect", _rgb(best[2]["color"]), best[2]["width"], lines=True)


def _erase_symbol(h: Hit, scan: bool, data: dict[str, Any], paths: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Erase one symbol: its outline (and lines inside it) plus its own letters only, so text that
    touches the outline (a "2A" fuse label, a neighbour's name) stays. A scan is whited out."""
    pad = _sym_pad(h)
    box = h.rect + (-0.5, -0.5, 0.5, 0.5)
    if scan:
        return [_redact(box, True, True, pad=pad)]
    ops = [dict(_redact(box, True, False, pad=pad), art_only=True), _erase_text(_letters(h.word, h.rotate, data), data)]
    ops += [_erase_text(_letters(w, h.rotate, data), data) for w in h.extra_words]
    if h.shape is not None and h.shape.kind == "split":
        # the letters inside a relay square (E / F, O / C) go with it
        inner = h.shape.rect + (-1, -1, 1, 1)
        ops += [_erase_text(_letters(r, h.rotate, data), data) for r, _ in data["words"] if inner.contains((r.tl + r.br) / 2)]
    if h.shape is not None and h.shape.lines:
        ops += _keep_neighbours(h.shape.rect, box + (-pad, -pad, pad, pad), paths)
    return ops


def _letters(word: pymupdf.Rect, rotate: int, data: dict[str, Any]) -> pymupdf.Rect:
    """The box to erase a word with. A text box runs past its letters (ascent / descent) and MuPDF
    removes every character whose box touches the erase box, so a label written just above or below
    ("2A" under a meter) would lose letters: erase through the middle of the word only."""
    if data["source"] != "text":
        return word + (-0.3, -0.3, 0.3, 0.3)
    inset = 0.22 * (word.height if rotate in (0, 180) else word.width)
    return word + ((-0.3, inset, 0.3, -inset) if rotate in (0, 180) else (inset, -0.3, -inset, 0.3))


def _keep_neighbours(rect: pymupdf.Rect, gone: pymupdf.Rect, paths: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A box drawn from separate lines often shares a side with the box next to it. Lines on the
    outline that are shorter than that side belong to the neighbour: draw them again after erasing."""
    out = []
    for p in paths:
        r = p["rect"]
        if p["n"] != 1 or len(p["pts"]) < 2 or not gone.contains(r):
            continue
        if r.width < 1.5 and min(abs(r.x0 - rect.x0), abs(r.x1 - rect.x1)) < 1.0:
            short = r.height < 0.9 * rect.height
        elif r.height < 1.5 and min(abs(r.y0 - rect.y0), abs(r.y1 - rect.y1)) < 1.0:
            short = r.width < 0.9 * rect.width
        else:
            continue
        if short:
            out.append({"op": "line", "p1": tuple(p["pts"][0]), "p2": tuple(p["pts"][-1]),
                        "color": _rgb(p["color"]) if p["color"] else (0, 0, 0), "width": p["width"] or 0.5,
                        "restore_from": tuple(gone)})
    return out


def _sym_pad(h: Hit) -> float:
    """Extra margin when erasing a symbol's outline (MuPDF drops a path only when fully covered)."""
    if h.shape is None:
        return 1.2
    return 1.0 if h.shape.lines else 2.0 + 8.0 * h.shape.width


def _span_at(spans: list[Span], r: pymupdf.Rect) -> Span | None:
    best, area = None, 0.0
    for s in spans:
        a = abs(s.rect & r)
        # on a tie the tighter span wins: a meter letter read inside its ring, not a loose OCR box
        # of the scale beside it ("0-500V") that happens to cover the ring too
        if a > area + 1e-6 or (best is not None and a > 0 and abs(a - area) <= 1e-6
                               and abs(s.rect) < abs(best.rect)):
            best, area = s, a
    return best


def _find(doc_id: str, version: int, doc: pymupdf.Document, pages: list[int], target: Target,
          clip: tuple[int, pymupdf.Rect] | None) -> list[Hit]:
    hits: list[Hit] = []
    for pno in pages:
        if clip and clip[0] != pno:
            continue
        page = doc[pno]
        data = _content(doc_id, version, doc, pno)
        area = clip[1] if clip else None
        shape_kind = registry.get().symbol_shape(target.text) if target.kind == "symbol" else ""
        if shape_kind in ("lamp", "lamps"):
            found = _find_lamps(pno, data, _paths(doc_id, version, doc, pno), area)
            # trip light: one lamp; phase indicating lamps: two or more in a row
            found = [h for h in found if h.shape is not None and h.shape.kind == shape_kind]
            hits += found
        elif shape_kind == "fuse":
            hits += _find_fuses(pno, data, _paths(doc_id, version, doc, pno), area)
        elif shape_kind in ("selector", "split"):
            hits += _find_labelled(pno, data, _paths(doc_id, version, doc, pno), target, area, shape_kind)
        elif target.kind == "symbol":
            tokens = set(target.tokens)
            # a meter letter must sit in its circle; a CT / ZCT / breaker name is written beside its body
            one_letter = all(len(t) <= 2 for t in tokens) and shape_kind not in BODY_BESIDE
            cands = [(r, t) for r, t in data["words"] if t.strip(".,:;()") in tokens]
            if area is not None:
                cands = [(r, t) for r, t in cands if r.intersects(area)]
            if not cands:
                continue
            paths = _paths(doc_id, version, doc, pno)
            ocr = data["source"] != "text"
            found: list[Hit] = []
            # a device whose name is written BESIDE its body (CT, ZCT, MCCB ...) is never drawn around
            # its name: its body is found next to the name later (_device_hit), so no enclosure here
            beside = shape_kind in BODY_BESIDE
            for r, t in cands:
                shape = _enclosure(r, paths, strict=ocr) if paths and not beside else None
                if shape is not None and _holds_other_text(shape.rect, r, data["words"]):
                    shape = None   # a table cell like "REV. A" or a big outline: a symbol holds its own letters only
                sp = _span_at(data["spans"], r)
                if shape is None and one_letter:
                    # a lone 'A' outside a symbol is just text; OCR of a scan: only a letter read on its own
                    if not ocr or sp is None or sp.text.strip(" .,:;()") != t.strip(".,:;()"):
                        continue
                rect = shape.rect if shape else _guess_ring(r, data["source"])
                found.append(Hit(pno, rect, r, t.strip(".,:;()"), sp, shape, _rotate_of(sp.dir) if sp else 0,
                                 sp.size if sp else r.height * 0.8, sp.color if sp else (0, 0, 0)))
            if shape_kind == "meters":        # only rows of meters (maximum demand ammeter: A A A)
                found = [_merge_row(g) for g in _meter_rows(found)[0]]
            elif _has_row_twin(target):       # a plain ammeter is not one circle of such a row
                found = _meter_rows(found)[1]
            found = _by_prefix(page, target, found, data["words"])
            hits += found
        else:
            needle = target.text.lower()
            for sp in data["spans"]:
                if needle not in sp.text.lower():
                    continue
                if area is not None and not sp.rect.intersects(area):
                    continue
                rects = page.search_for(target.text, clip=sp.rect + (-1, -1, 1, 1)) if data["source"] == "text" else []
                rect = pymupdf.Rect(sp.rect)
                rects = [x for x in rects if sp.rect.contains((x.tl + x.br) / 2)]
                if rects:
                    rect = pymupdf.Rect(rects[0])
                    for x in rects[1:]:
                        rect |= x
                hits.append(Hit(pno, rect, pymupdf.Rect(sp.rect), sp.text, sp, None, _rotate_of(sp.dir),
                                sp.size, sp.color))
            if data["source"] == "text" and not any(h.page == pno for h in hits):
                # the phrase runs across two spans: take the PDF's own search
                for q in page.search_for(target.text, clip=area):
                    q = pymupdf.Rect(q)
                    sp = _span_at(data["spans"], q)
                    hits.append(Hit(pno, q, q, target.text, None, None, _rotate_of(sp.dir) if sp else 0,
                                    sp.size if sp else q.height * 0.8, sp.color if sp else (0, 0, 0)))
    return hits


def _holds_other_text(shape: pymupdf.Rect, word: pymupdf.Rect, words: list[tuple[pymupdf.Rect, str]]) -> bool:
    """Another word sits inside the shape too (a title block cell "REV. A", not an A meter)."""
    for w, t in words:
        if not t.strip() or abs(w & word) > 0.5 * min(abs(w), abs(word)):
            continue  # the letter itself
        if shape.contains((w.tl + w.br) / 2):
            return True
    return False


ROW_MIN = 3   # circles in a row that make one maximum demand meter


def _prefix_word(page: pymupdf.Page, h: Hit, prefix: str,
                 words: list[tuple[pymupdf.Rect, str]]) -> pymupdf.Rect | None:
    """The prefix letter ("D" of a digital relay) written just before the symbol on screen."""
    sx = pymupdf.Point(*_view_dir(page, 1, 0))
    hc = (h.rect.tl + h.rect.br) / 2
    for r, t in words:
        if t.strip(".,:;()") != prefix:
            continue
        c = (r.tl + r.br) / 2
        if (c - hc).x * sx.x + (c - hc).y * sx.y < 0 and _rect_gap(r, h.rect) <= 1.2 * h.size:
            return r
    return None


def _by_prefix(page: pymupdf.Page, target: Target, hits: list[Hit],
               words: list[tuple[pymupdf.Rect, str]]) -> list[Hit]:
    """A symbol with a prefix ("D" + ELR box) keeps only the hits with that letter before them (and
    erases it too); the plain symbol (ELR) leaves those to it."""
    reg = registry.get()
    info = reg.symbol_info(target.text)
    if info is not None and info.prefix:
        out = []
        for h in hits:
            w = _prefix_word(page, h, info.prefix, words)
            if w is not None:
                h.extra_words = [*h.extra_words, w]
                out.append(h)
        return out
    twins = [s.prefix for k in SYMBOLS if k != target.text and (s := reg.symbol_info(k)) is not None and s.prefix
             and set(s.tokens) & set(target.tokens) and s.shape == reg.symbol_shape(target.text)]
    return [h for h in hits if not any(_prefix_word(page, h, p, words) is not None for p in twins)]


def _has_row_twin(t: Target) -> bool:
    """Another symbol is a row of this one's circles (ammeter -> maximum demand ammeter)."""
    reg = registry.get()
    return any(k != t.text and reg.symbol_shape(k) == "meters" and set(SYMBOLS[k][1]) & set(t.tokens)
               for k in SYMBOLS)


def _meter_rows(hits: list[Hit]) -> tuple[list[list[Hit]], list[Hit]]:
    """Meter circles of the same size side by side on one straight wire, ROW_MIN or more: (rows,
    the other hits)."""
    circ = [h for h in hits if h.shape is not None and h.shape.kind == "circle"]
    parent = list(range(len(circ)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(circ):
        da, ca = min(a.rect.width, a.rect.height), (a.rect.tl + a.rect.br) / 2
        for j in range(i + 1, len(circ)):
            b = circ[j]
            db, cb = min(b.rect.width, b.rect.height), (b.rect.tl + b.rect.br) / 2
            if abs(da - db) > 0.25 * max(da, db):
                continue
            dx, dy = abs(ca.x - cb.x), abs(ca.y - cb.y)
            gap = 3.0 * max(da, db)
            if (dy <= 0.25 * da and dx <= gap) or (dx <= 0.25 * da and dy <= gap):
                parent[root(i)] = root(j)
    groups: dict[int, list[Hit]] = {}
    for i, h in enumerate(circ):
        groups.setdefault(root(i), []).append(h)
    rows = [g for g in groups.values() if len(g) >= ROW_MIN]
    in_row = {id(h) for g in rows for h in g}
    return rows, [h for h in hits if id(h) not in in_row]


def _merge_row(row: list[Hit]) -> Hit:
    row = sorted(row, key=lambda h: (h.rect.x0, h.rect.y0))
    first = row[0]
    box = pymupdf.Rect(first.rect)
    for h in row[1:]:
        box |= h.rect
    assert first.shape is not None
    return Hit(first.page, box, first.word, first.text, first.span,
               Shape(pymupdf.Rect(box), "meters", first.shape.color, first.shape.width),
               first.rotate, first.size, first.color, [h.word for h in row[1:]])


def _plain_box(r: pymupdf.Rect, paths: list[dict[str, Any]]) -> bool:
    """Nothing but (at most) the wire inside: no diagonal, no dark filled part (a DB symbol is a box
    with a diagonal and one half filled). A white fill (a fuse drawn over the wire) is fine."""
    inner = r + (-0.4, -0.4, 0.4, 0.4)
    for p in paths:
        pr = p["rect"]
        if not inner.contains(pr):
            continue
        if p.get("filled"):
            return False
        if p["re"]:
            continue   # a box: its points are corners, not a line
        pts = p["pts"]
        for a, b in zip(pts[::2], pts[1::2]):
            if abs(a.x - b.x) > 0.25 * r.width and abs(a.y - b.y) > 0.25 * r.height:
                return False
    return True


def _on_wire(r: pymupdf.Rect, paths: list[dict[str, Any]]) -> bool:
    """A fuse sits in a wire: a thin line leaves the middle of one of its short ends (a cell of a title
    block table has none)."""
    horiz = r.width >= r.height
    c = (r.tl + r.br) / 2
    own = r + (-1.0, -1.0, 1.0, 1.0)
    for sign in (-1, 1):
        near, far = ((pymupdf.Point((r.x0 if sign < 0 else r.x1) + sign * k, c.y) if horiz
                      else pymupdf.Point(c.x, (r.y0 if sign < 0 else r.y1) + sign * k)) for k in (0.8, 2.0))
        for p in paths:
            pr = p["rect"]
            if own.contains(pr) or min(pr.width, pr.height) > 1.2:
                continue                   # a side of the box itself, or not a thin line
            box = pr + (-0.2, -0.2, 0.2, 0.2)
            if box.contains(near) and box.contains(far):
                return True
    return False


def _find_fuses(pno: int, data: dict[str, Any], paths: list[dict[str, Any]],
                area: pymupdf.Rect | None) -> list[Hit]:
    """Fuses: a thin box on the wire (about three times as long as it is wide), usually with its
    rating ("2A") beside it; or the word FUSE."""
    ts = statistics.median([s.size for s in data["spans"]] or [6.0])
    hits: list[Hit] = []
    for p in paths:
        r = p["rect"]
        if not p["re"] and not (p["n"] == 4 and not p.get("curve")):
            continue
        long_, short = max(r.width, r.height), min(r.width, r.height)
        if short < 0.3 or not (2.2 <= long_ / short <= 5.5 and 0.8 * ts <= long_ <= 6 * ts):
            continue
        if area is not None and not r.intersects(area):
            continue
        if any(abs(r & h.rect) > 0.5 * abs(r) for h in hits):
            continue
        if any(r.contains((w.tl + w.br) / 2) for w, _ in data["words"]) or not _plain_box(r, paths) \
                or not _on_wire(r, paths):
            continue   # letters inside: a label box, not a fuse; no wire: a cell of a table
        hits.append(Hit(pno, pymupdf.Rect(r), pymupdf.Rect(r), "fuse", None,
                        Shape(pymupdf.Rect(r), "rect", _rgb(p["color"]), p["width"] or 0.5),
                        0 if r.width >= r.height else 90, ts, _rgb(p["color"])))
    # CAD exports often draw the fuse as four separate lines: two long sides and two short ends
    segs = [(p, p["pts"][0], p["pts"][-1]) for p in paths if p["n"] == 1 and len(p["pts"]) >= 2]
    for horiz in (True, False):
        longs = [(p, a, b) for p, a, b in segs if (abs(a.y - b.y) < 0.2 if horiz else abs(a.x - b.x) < 0.2)
                 and 0.8 * ts <= abs(a - b) <= 6 * ts]
        ends = [(a, b) for _, a, b in segs if (abs(a.x - b.x) < 0.2 if horiz else abs(a.y - b.y) < 0.2)]
        for i, (p1, a1, b1) in enumerate(longs):
            lo1, hi1 = sorted((a1.x, b1.x) if horiz else (a1.y, b1.y))
            c1 = a1.y if horiz else a1.x
            for p2, a2, b2 in longs[i + 1:]:
                lo2, hi2 = sorted((a2.x, b2.x) if horiz else (a2.y, b2.y))
                c2 = a2.y if horiz else a2.x
                gap, length = abs(c1 - c2), hi1 - lo1
                if abs(lo1 - lo2) > 0.4 or abs(hi1 - hi2) > 0.4 or not 0.18 * length <= gap <= 0.45 * length:
                    continue
                cmin, cmax = min(c1, c2), max(c1, c2)

                def has_end(at: float) -> bool:
                    for ea, eb in ends:
                        k = ea.x if horiz else ea.y
                        s0, s1 = sorted((ea.y, eb.y) if horiz else (ea.x, eb.x))
                        # the end is only as long as the fuse is wide (a meter box side runs on: its lid)
                        if abs(k - at) < 0.4 and s0 <= cmin + 0.3 and s1 >= cmax - 0.3                                 and s1 - s0 <= (cmax - cmin) * 1.5 + 0.5:
                            return True
                    return False

                if not (has_end(lo1) and has_end(hi1)):
                    continue
                r = pymupdf.Rect(lo1, cmin, hi1, cmax) if horiz else pymupdf.Rect(cmin, lo1, cmax, hi1)
                if (area is not None and not r.intersects(area)) or any(abs(r & h.rect) > 0.3 * abs(r) for h in hits):
                    continue
                if any(r.contains((w.tl + w.br) / 2) for w, _ in data["words"]) or not _plain_box(r, paths) \
                        or not _on_wire(r, paths):
                    continue
                hits.append(Hit(pno, r, pymupdf.Rect(r), "fuse", None,
                                Shape(pymupdf.Rect(r), "rect", _rgb(p1["color"]), p1["width"] or 0.5, lines=True),
                                0 if horiz else 90, ts, _rgb(p1["color"])))
    for r, t in data["words"]:   # a fuse written as its name
        if t.strip(".,:;()").upper() == "FUSE" and (area is None or r.intersects(area))                 and not any(h.rect.intersects(r) for h in hits):
            sp = _span_at(data["spans"], r)
            hits.append(Hit(pno, _guess_ring(r, data["source"]), r, "FUSE", sp, None,
                            _rotate_of(sp.dir) if sp else 0, sp.size if sp else ts, (0, 0, 0)))
    return hits


def _find_lamps(pno: int, data: dict[str, Any], paths: list[dict[str, Any]],
                area: pymupdf.Rect | None) -> list[Hit]:
    """Indicator lamps: a small circle with short rays around it (or a cross through it). Lamps next
    to each other on one wire (L1 L2 L3) are one symbol."""
    circles = [p for p in paths if not p["re"] and (p["n"] >= 6 or (p.get("curve") and p["n"] >= 4))
               and 2.5 <= p["rect"].width <= 30
               and 0.8 <= p["rect"].width / max(p["rect"].height, 0.01) <= 1.25]
    diag = [p for p in paths if p["n"] == 1 and p["rect"].width > 0.4 and p["rect"].height > 0.4
            and 0.5 <= p["rect"].width / p["rect"].height <= 2.0]
    lamps: list[tuple[pymupdf.Rect, dict[str, Any]]] = []
    for cp in circles:
        r = cp["rect"]
        if area is not None and not r.intersects(area):
            continue
        c, dia = (r.tl + r.br) / 2, r.width
        rays = cross = 0
        for q in diag:
            qr = q["rect"]
            dist = abs((qr.tl + qr.br) / 2 - c)
            size = max(qr.width, qr.height)
            if 0.45 * dia <= dist <= 1.2 * dia and size <= 0.9 * dia:
                rays += 1
            elif dist <= 0.15 * dia and size >= 0.9 * dia:
                cross += 1
        if rays >= 3 or cross >= 2:
            lamps.append((r, cp))
    # lamps in a row (or a column) are one group
    groups: list[list[tuple[pymupdf.Rect, dict[str, Any]]]] = []
    for lamp in sorted(lamps, key=lambda x: (x[0].x0, x[0].y0)):
        r = lamp[0]
        c = (r.tl + r.br) / 2
        for g in groups:
            lr = g[-1][0]
            lc = (lr.tl + lr.br) / 2
            dx, dy = abs(c.x - lc.x), abs(c.y - lc.y)
            if (dy < 0.3 * r.height and dx < 3.5 * r.width) or (dx < 0.3 * r.width and dy < 3.5 * r.height):
                g.append(lamp)
                break
        else:
            groups.append([lamp])
    hits = []
    for g in groups:
        dia = g[0][0].width
        body = pymupdf.Rect(g[0][0])
        for r, _ in g:
            body |= r
        body += (-0.65 * dia, -0.65 * dia, 0.65 * dia, 0.65 * dia)   # the rays
        near = body + (-2 * dia, -2 * dia, 2 * dia, 2 * dia)
        labels = [w for w, t in data["words"] if re.fullmatch(r"L[123]|[RYB]", t.strip(".,:;()")) and near.contains(w)]
        sp = _span_at(data["spans"], labels[0]) if labels else None
        c = (body.tl + body.br) / 2
        word = labels[0] if labels else pymupdf.Rect(c.x - 0.1, c.y - 0.1, c.x + 0.1, c.y + 0.1)
        p0 = g[0][1]
        shape = Shape(body, "lamps" if len(g) > 1 else "lamp", _rgb(p0["color"]), p0["width"] or 0.5, lines=True)
        hits.append(Hit(pno, body, word, "lamps", sp, shape, _rotate_of(sp.dir) if sp else 0,
                        sp.size if sp else 1.2 * dia, sp.color if sp else (0, 0, 0), labels[1:]))
    return hits


def _find_labelled(pno: int, data: dict[str, Any], paths: list[dict[str, Any]], target: Target,
                   area: pymupdf.Rect | None, kind: str) -> list[Hit]:
    """Symbols whose name is written next to them (AS / VS selector circles, IDMTL relay squares):
    find the name, then the nearest small circle / square."""
    tokens = set(target.tokens)
    if tokens & set(target.only):   # "remove IDMTL": not the DTL square beside it
        tokens &= set(target.only)
    hits = []
    for wr, t in data["words"]:
        if t.strip(".,:;()") not in tokens or (area is not None and not wr.intersects(area)):
            continue
        wh, wc = wr.height, (wr.tl + wr.br) / 2
        best: tuple[float, dict[str, Any]] | None = None
        for p in paths:
            r = p["rect"]
            # a relay square drawn from loose lines (CAD export): its corner-to-corner slash spans the box
            slash = kind == "split" and p["n"] == 1 and len(p["pts"]) == 2 and min(r.width, r.height) > 0.4 * wh
            if r.contains(wc) or (p["n"] < 3 and not p["re"] and not slash):
                continue
            if not (0.4 * wh <= r.width <= 4 * wh and 0.4 * wh <= r.height <= 4 * wh
                    and 0.6 <= r.width / max(r.height, 0.01) <= 1.6):
                continue
            dist = abs((r.tl + r.br) / 2 - wc)
            if dist <= 3.5 * wh and (best is None or dist < best[0]):
                best = (dist, p)
        if best is None:
            continue
        p = best[1]
        sp = _span_at(data["spans"], wr)
        hits.append(Hit(pno, pymupdf.Rect(p["rect"]), wr, t.strip(".,:;()"), sp,
                        Shape(pymupdf.Rect(p["rect"]), kind, _rgb(p["color"]), p["width"] or 0.5, lines=True),
                        _rotate_of(sp.dir) if sp else 0, sp.size if sp else wh * 0.8,
                        sp.color if sp else (0, 0, 0)))
    return hits


def _guess_ring(word: pymupdf.Rect, source: str) -> pymupdf.Rect:
    """No vector circle found (scan / OCR): the symbol is about twice the letter height."""
    pad = word.height * (0.75 if source != "text" else 0.25)
    return word + (-pad, -pad, pad, pad)


# ------------------------------------------------------------------ planning

@dataclass
class Change:
    id: str
    page: int
    kind: str                     # remove | replace | add | text | erase
    title: str
    detail: str
    box: pymupdf.Rect
    ops: list[dict[str, Any]] = field(default_factory=list)


def _occupied(words: list[pymupdf.Rect], paths: list[pymupdf.Rect], r: pymupdf.Rect, ignore: pymupdf.Rect,
              bounds: pymupdf.Rect) -> float:
    """How much is already drawn inside r (text counts double: covering words is worst)."""
    if not r in bounds:
        return 1e12
    m = 0.25 * max(r.width, r.height)  # keep a little clear space around the new symbol
    probe = r + (-m, -m, m, m)
    area = r.width * r.height
    score = sum(2 * abs(w & probe) + 0.5 * area for w in words if w.intersects(probe) and not ignore.contains(w))
    for pr in paths:
        if pr.intersects(probe) and not ignore.contains(pr):
            score += max(abs(pr & probe), 0.3 * area)
    return score


def _place_next(doc_id: str, version: int, doc: pymupdf.Document, pno: int, ref: pymupdf.Rect,
                size: pymupdf.Rect, side: str) -> pymupdf.Rect:
    """Where to draw a new symbol beside `ref`: on the requested side (or any side), at the nearest
    spot that is free of other text and lines."""
    page = doc[pno]
    w, h = size.width, size.height
    gap = 0.3 * max(w, h)
    c = (ref.tl + ref.br) / 2
    reach = 6 * max(w, h, ref.width, ref.height)
    win = pymupdf.Rect(c.x - reach, c.y - reach, c.x + reach, c.y + reach)
    data = _content(doc_id, version, doc, pno)
    words = [r for r, _ in data["words"] if r.intersects(win)]
    paths = [p["rect"] for p in _paths(doc_id, version, doc, pno) if p["rect"].intersects(win)]
    bounds = page.rect * page.derotation_matrix
    sides = {"right": (1, 0), "left": (-1, 0), "below": (0, 1), "above": (0, -1)}
    own = ref + (-1, -1, 1, 1)     # ref's own outline (its lines carry a little width)
    best: tuple[float, pymupdf.Rect] | None = None
    for name, (vx, vy) in sides.items():
        if side in sides and name != side:
            continue
        dx, dy = _view_dir(page, vx, vy)
        for k, step_ in enumerate((0.0, 0.5, 1.0, 1.6, 2.4)):
            ext = step_ * max(w, h)
            cx = c.x + dx * (ref.width / 2 + gap + w / 2 + ext)
            cy = c.y + dy * (ref.height / 2 + gap + h / 2 + ext)
            r = pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
            score = _occupied(words, paths, r, own, bounds) + k * 0.12 * w * h
            # the short wire that joins it to ref must not cross other lines either
            if abs(dx) > abs(dy):
                x0, x1 = (ref.x1, r.x0) if dx > 0 else (r.x1, ref.x0)
                lane = pymupdf.Rect(x0 + 0.6, c.y - 0.4, x1 - 0.6, c.y + 0.4)
            else:
                y0, y1 = (ref.y1, r.y0) if dy > 0 else (r.y1, ref.y0)
                lane = pymupdf.Rect(c.x - 0.4, y0 + 0.6, c.x + 0.4, y1 - 0.6)
            if lane.width > 0 and lane.height > 0:
                score += 4 * w * h * sum(1 for pr in paths if pr.intersects(lane) and not own.contains(pr))
            if best is None or score < best[0]:
                best = (score, r)
    assert best is not None
    return best[1]


def _token_for(t: Target) -> str:
    """Letters written in (or for) a symbol: its first token, else the label written beside it."""
    if t.kind != "symbol":
        return t.text
    if t.tokens:
        return t.tokens[0]
    info = registry.get().symbol_info(t.text)
    return (info.label if info and info.label else t.word or t.text).upper()


def _centered_text(rect: pymupdf.Rect, text: str, size: float, color: tuple[float, float, float], rotate: int,
                   fit: float | None = None, squeeze: float = 1.0) -> dict[str, Any]:
    """Text centred on rect. squeeze narrows Helvetica to match a condensed drawing font."""
    width = pymupdf.get_text_length(text, fontname=FONT, fontsize=size) * squeeze
    if fit and width > fit:
        size = max(size * fit / width, 2.0)
        width = pymupdf.get_text_length(text, fontname=FONT, fontsize=size) * squeeze
    c = (rect.tl + rect.br) / 2
    a = 0.35 * size                      # half the cap height: baseline sits this far below centre
    origin = {0: (c.x - width / 2, c.y + a), 90: (c.x + a, c.y + width / 2),
              180: (c.x + width / 2, c.y - a), 270: (c.x - a, c.y - width / 2)}[rotate]
    return {"op": "text", "origin": origin, "text": text, "size": size, "color": color, "rotate": rotate,
            "squeeze": squeeze}


def _squeeze_of(h: Hit) -> float:
    """How much narrower the drawing font is than Helvetica, measured on the found text."""
    helv = pymupdf.get_text_length(h.text, fontname=FONT, fontsize=h.size)
    seen = h.word.width if h.rotate in (0, 180) else h.word.height
    return min(1.0, max(0.55, seen / helv)) if helv > 0 else 1.0


def _redact(rect: pymupdf.Rect, graphics: bool, fill: bool, pad: float = 0.0) -> dict[str, Any]:
    """Blank `rect`. graphics=True also deletes drawn lines lying inside rect+pad: MuPDF only drops a
    path when its (generous, stroke-widened) box is covered, so a circle needs a few points of pad."""
    return {"op": "redact", "rect": tuple(rect), "graphics": graphics, "fill": fill, "pad": pad}


def _plan_file(doc_id: str, plan_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", plan_id or ""):
        raise EditError("This preview has expired. Send the prompt again.")
    return _dir(doc_id) / "plans" / f"{plan_id}.json"


def _save_plan_request(doc_id: str, plan_id: str, cmd: Command, selection: dict[str, Any] | None,
                       current_page: int | None, version: int) -> None:
    """What a preview was made from, kept beside the PDF: a preview still open after the backend restarted
    (or reloaded) is made again from it on Apply, instead of "This preview has expired"."""
    folder = _dir(doc_id) / "plans"
    try:
        folder.mkdir(exist_ok=True)
        now = time.time()
        for f in folder.glob("*.json"):
            if now - f.stat().st_mtime > PLAN_TTL_S:
                f.unlink(missing_ok=True)
        _plan_file(doc_id, plan_id).write_text(json.dumps(
            {"cmd": cmd.to_dict(), "selection": selection, "current_page": current_page, "version": version}))
    except OSError:
        log.warning("could not keep the preview request %s", plan_id)


def _command_of(d: dict[str, Any]) -> Command:
    def tgt(x: dict[str, Any] | None) -> Target | None:
        return Target(**x) if x else None
    return Command(d["action"], tgt(d.get("target")), tgt(d.get("new")), d.get("page"), d.get("side", "auto"),
                   bool(d.get("in_selection")))


def _plan_again(doc_id: str, plan_id: str) -> dict[str, Any] | None:
    """A preview lost from memory (the backend restarted): made again from its saved request, the same
    changes with the same ids (c1, c2 ...), if the drawing is still the version it was made on."""
    f = _plan_file(doc_id, plan_id)
    try:
        if not f.is_file() or time.time() - f.stat().st_mtime > PLAN_TTL_S:
            return None
        req = json.loads(f.read_text())
        cmd = _command_of(req["cmd"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    version, changes, _, _ = _plan_changes(doc_id, cmd, req.get("selection"), req.get("current_page"))
    if version != req.get("version"):
        return {"doc": doc_id, "version": req.get("version"), "changes": [], "t": time.time()}
    return {"doc": doc_id, "version": version, "changes": changes, "t": time.time()}


def _plan_changes(doc_id: str, cmd: Command, selection: dict[str, Any] | None, current_page: int | None
                  ) -> tuple[int, list[Change], list[dict[str, Any]], bool]:
    """(version, changes, what the preview shows, in the selected area)."""
    meta = _meta(doc_id)
    version = meta["current"]
    with pymupdf.open(pdf_path(doc_id)) as doc:
        n = doc.page_count
        clip = None
        if selection:
            spno = int(selection.get("page", 1)) - 1
            if not 0 <= spno < n:
                raise EditError("The selected area is on a page that does not exist.")
            clip = (spno, _from_view(doc[spno], [float(x) for x in selection["box"]]))
        if cmd.page is not None and not 1 <= cmd.page <= n:
            raise EditError(f"This PDF has {n} page{'s' if n != 1 else ''}. There is no page {cmd.page}.")
        pages = [cmd.page - 1] if cmd.page else list(range(min(n, MAX_PAGES_SEARCH)))
        sel = clip if cmd.in_selection else None
        changes = _build(doc_id, version, doc, cmd, pages, sel, clip)
        if len(changes) > MAX_CHANGES:
            changes = changes[:MAX_CHANGES]
        view = [{
            "id": c.id, "page": c.page + 1, "kind": c.kind, "title": c.title, "detail": c.detail,
            "box": _to_view(doc[c.page], c.box),
        } for c in changes]
    return version, changes, view, sel is not None


def plan(doc_id: str, cmd: Command, selection: dict[str, Any] | None, current_page: int | None) -> dict[str, Any]:
    version, changes, view, in_sel = _plan_changes(doc_id, cmd, selection, current_page)
    plan_id = uuid.uuid4().hex
    _save_plan_request(doc_id, plan_id, cmd, selection, current_page, version)
    with _lock:
        now = time.time()
        for k in [k for k, v in _plans.items() if now - v["t"] > PLAN_TTL_S]:
            _plans.pop(k, None)
        _plans[plan_id] = {"doc": doc_id, "version": version, "changes": changes, "t": now}
    return {"plan_id": plan_id, "changes": view, "summary": _summary(cmd, view, in_sel),
            "command": cmd.to_dict()}


def _summary(cmd: Command, view: list[dict[str, Any]], in_sel: bool) -> str:
    where = " in the selected area" if in_sel else (f" on page {cmd.page}" if cmd.page else "")
    k = len(view)
    if k == 0:
        if cmd.target is not None:
            what = cmd.target.label
            tip = (" If an earlier edit replaced or removed it, it is no longer on the drawing: check the "
                   "history or press Undo. You can also select a spot on the drawing and send the prompt again."
                   if cmd.target.kind == "symbol" else
                   " Check the spelling, or zoom in and copy the text exactly as it is written.")
            return f"No {what} found{where}.{tip}"
        return "Nothing to change."
    pages = sorted({c["page"] for c in view})
    on = f" on page {pages[0]}" if len(pages) == 1 else f" on {len(pages)} pages"
    verb = {"remove": "remove", "replace": "change", "add": "add", "add_text": "add", "erase_area": "erase"}[cmd.action]
    noun = "change" if k == 1 else "changes"
    return f"{k} {noun} ready to {verb}{where or on}. Untick any you want to keep as they are, then apply."


def _build(doc_id: str, version: int, doc: pymupdf.Document, cmd: Command, pages: list[int],
           sel: tuple[int, pymupdf.Rect] | None, clip: tuple[int, pymupdf.Rect] | None) -> list[Change]:
    out: list[Change] = []

    def add(page: int, kind: str, title: str, detail: str, box: pymupdf.Rect, ops: list[dict[str, Any]]) -> None:
        out.append(Change(f"c{len(out) + 1}", page, kind, title, detail, pymupdf.Rect(box), ops))

    if cmd.action == "erase_area":
        if clip is None:
            raise EditError("Select an area on the drawing first, then ask to erase it.")
        add(clip[0], "erase", "Erase the selected area", f"Page {clip[0] + 1}", clip[1],
            [_redact(clip[1], True, True)])
        return out

    if cmd.action == "add_text":
        if clip is None or cmd.new is None:
            raise EditError("Select where the text should go, then send again.")
        page = doc[clip[0]]
        r = clip[1]
        data = _content(doc_id, version, doc, clip[0])
        sizes = [s.size for s in data["spans"]] or [8.0]
        size = statistics.median(sizes)
        rot = _rotate_of(_view_dir(page, 1, 0))
        add(clip[0], "text", f"Add text {cmd.new.label}", f"Page {clip[0] + 1}", r,
            [_centered_text(r, cmd.new.text, size, (0, 0, 0), rot, fit=None)])
        return out

    if cmd.action == "add" and cmd.target is None:
        if clip is None or cmd.new is None:
            raise EditError("Say where to add it, or select a spot on the drawing first.")
        out_add = _new_symbol(doc, doc_id, version, clip[0], clip[1], cmd.new, None)
        add(clip[0], "add", f"Add {cmd.new.label}", f"Page {clip[0] + 1}", out_add[0], out_add[1])
        return out

    if cmd.target is None:
        raise EditError("Say what to change, for example: Replace ammeter with voltmeter.")
    hits = []
    if cmd.action == "replace" and cmd.new is not None and cmd.new.kind == "symbol" and cmd.target.kind == "text":
        # "replace VS with ammeter": VS is read as plain text (English "vs"), but written in capitals
        # it is the selector's own name: when that symbol is on the drawing, the symbol is replaced
        key = next((k for k, (_, toks, _) in SYMBOLS.items()
                    if len(cmd.target.text) >= 2 and cmd.target.text.isupper() and cmd.target.text in toks), None)
        if key is not None:
            hits = _find(doc_id, version, doc, pages, symbol(key), sel)
            if hits:
                cmd = Command(cmd.action, symbol(key), cmd.new, cmd.page, cmd.side, cmd.in_selection)
    if not hits:
        hits = _find(doc_id, version, doc, pages, cmd.target, sel)
    if not hits and cmd.action == "add" and cmd.target.kind == "symbol":
        # "add X next to the ammeter" only needs a place: when no plain ammeter is left (an earlier
        # edit replaced it), a symbol with the same letter (the A A A maximum demand ammeter) will do
        for k, (_, toks, _) in SYMBOLS.items():
            if k != cmd.target.text and set(toks) & set(cmd.target.tokens):
                hits = _find(doc_id, version, doc, pages, symbol(k), sel)
                if hits:
                    cmd = Command(cmd.action, symbol(k), cmd.new, cmd.page, cmd.side, cmd.in_selection)
                    break
    hits.sort(key=lambda h: (h.page, round(h.rect.y0 / 20), h.rect.x0))

    for h in hits:
        page = doc[h.page]
        data = _content(doc_id, version, doc, h.page)
        scan = data["scan"]
        where = f"Page {h.page + 1}"
        key = cmd.target.text if cmd.target.kind == "symbol" else cmd.target.of   # the symbol it is, if any
        if cmd.action == "remove":
            if key:
                # the symbol goes with its rating text ("63AF/ 63AT TPN MCCB", "0-1500A")
                dev = _device_hit(doc_id, version, doc, h, key)
                paths = _paths(doc_id, version, doc, h.page)
                ops = _erase_symbol(dev, scan, data, paths)
                if not scan:
                    # no gap where it was: the wire runs straight through again
                    pad = _sym_pad(dev)
                    ops += (_close_wire(_wire_ends(paths, dev.rect, pad))
                            or _close_wire(_wire_ends(paths, dev.rect, pad, anywhere=True), straight=True))
                add(h.page, "remove", f"Remove {cmd.target.label.lower() if cmd.target.kind == 'symbol' else cmd.target.label}",
                    where, _all_of(dev), ops)
            else:
                if h.span is not None and h.span.text.strip().lower() != cmd.target.text.lower():
                    # remove the words from a longer label: rewrite the rest of it
                    rest = re.sub(re.escape(cmd.target.text), "", h.span.text, flags=re.I)
                    rest = re.sub(r"\s{2,}", " ", rest).strip()
                    add(h.page, "remove", f"Remove {cmd.target.label}", f"{where}: “{h.span.text.strip()}” → “{rest}”",
                        h.rect, _rewrite(h.span, rest, data))
                else:
                    add(h.page, "remove", f"Remove {cmd.target.label}", where, h.rect,
                        [_erase_text(h.rect + (-0.3, -0.3, 0.3, 0.3), data)])
        elif cmd.action == "replace" and cmd.new is not None:
            if cmd.target.kind == "symbol" and cmd.new.kind == "symbol":
                # the whole symbol goes (outline + letters) and the new one is drawn in its own shape
                old_box, box, ops = _swap_device(doc_id, version, doc, h, key, cmd.new, scan)
                add(h.page, "replace", f"{cmd.target.label} → {cmd.new.label}",
                    f"{where}: the {cmd.target.label.lower()} symbol becomes {_a(cmd.new.label.lower())} symbol",
                    old_box | box, ops)
            elif cmd.new.kind == "symbol" and _is_label(cmd.target, h):
                # "replace MCCB with ammeter": the device the label names (or the label itself) becomes
                # the full new symbol, drawn so it is found again as that symbol
                old_box, box, ops = _swap_device(doc_id, version, doc, h, key or None, cmd.new, scan)
                add(h.page, "replace", f"{cmd.target.label} → {cmd.new.label}",
                    f"{where}: {cmd.target.label} becomes {_a(cmd.new.label.lower())} symbol", old_box | box, ops)
            elif cmd.target.kind == "symbol" or (h.shape is not None):
                token = _token_for(cmd.new)
                fit = (h.shape.rect.width if h.shape else h.rect.width) * 0.78
                if h.rotate in (90, 270):
                    fit = (h.shape.rect.height if h.shape else h.rect.height) * 0.78
                ops = [_erase_text(h.word + (-0.2, -0.2, 0.2, 0.2), data),
                       _centered_text(h.word, token, h.size, h.color, h.rotate, fit=fit, squeeze=_squeeze_of(h))]
                add(h.page, "replace", f"{cmd.target.label} → {cmd.new.label}",
                    f"{where}: “{h.text}” becomes “{token}”", h.rect, ops)
            else:
                old = h.span.text if h.span is not None else h.text
                new_text = re.sub(re.escape(cmd.target.text), _token_for(cmd.new).replace("\\", "\\\\"), old,
                                  flags=re.I)
                if h.span is None:
                    ops = [_erase_text(h.rect + (-0.2, -0.2, 0.2, 0.2), data),
                           _centered_text(h.rect, _token_for(cmd.new), h.size, h.color, h.rotate)]
                else:
                    ops = _rewrite(h.span, new_text, data)
                add(h.page, "replace", f"{cmd.target.label} → {cmd.new.label}",
                    f"{where}: “{old.strip()}” becomes “{new_text.strip()}”", h.rect, ops)
        elif cmd.action == "add" and cmd.new is not None:
            box, ops = _new_symbol(doc, doc_id, version, h.page, h.rect, cmd.new, h, cmd.side)
            add(h.page, "add", f"Add {cmd.new.label}", f"{where}: beside the {cmd.target.label.lower()}", box, ops)
        del page
    return out


def _erase_text(rect: pymupdf.Rect, data: dict[str, Any]) -> dict[str, Any]:
    """Blank one piece of text. Real text: remove the characters. Scans: white out the pixels.
    Text drawn as lines (CAD 'explode'): remove the strokes that lie inside its box."""
    if data["source"] == "text":
        return _redact(rect, False, False)
    if data["scan"]:
        return _redact(rect, False, True)
    return _redact(rect, True, False, pad=1.2)


def _rewrite(sp: Span, new_text: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """Replace a whole text span: blank it and write the new text from the same start point."""
    ops = [_erase_text(sp.rect + (-0.2, -0.2, 0.2, 0.2), data)]
    if not new_text.strip():
        return ops
    old_w = pymupdf.get_text_length(sp.text, fontname=FONT, fontsize=sp.size)
    span_len = sp.rect.width if sp.dir[1] == 0 else sp.rect.height
    # The drawing font is usually narrower than Helvetica: squeeze the new text the same amount
    squeeze = min(1.0, max(0.55, span_len / old_w)) if old_w > 0 else 1.0
    ops.append({"op": "text", "origin": tuple(sp.origin), "text": new_text, "size": sp.size, "color": sp.color,
                "rotate": _rotate_of(sp.dir), "squeeze": squeeze})
    return ops


def _new_symbol(doc: pymupdf.Document, doc_id: str, version: int, pno: int, ref: pymupdf.Rect, new: Target,
                hit: Hit | None, side: str = "auto") -> tuple[pymupdf.Rect, list[dict[str, Any]]]:
    """A new symbol beside `hit` (or centred on `ref`, a selected spot), in its own shape."""
    page = doc[pno]
    data = _content(doc_id, version, doc, pno)
    size_txt = hit.size if hit else statistics.median([s.size for s in data["spans"]] or [8.0])
    rot = hit.rotate if hit else _rotate_of(_view_dir(page, 1, 0))
    color = _ink(hit.shape.color) if hit and hit.shape else (0, 0, 0)
    width = hit.shape.width if hit and hit.shape else 0.6
    d = _normal_size(hit) if hit and hit.shape else max(2.4 * size_txt, 8.0)
    kind, sym = _symbol_of(new)
    ms = _meter_size(doc_id, version, doc, pno)
    if ms:
        # drawn at the size of the page's own meters, not of whatever box it is put next to
        d = ms if kind in ("circle", "meters", "lamp", "lamps") else min(max(d, 0.9 * ms), 1.3 * ms)
    ux, uy = _frame(page)
    w, h = pdf_symbols.size(kind, sym, d, size_txt)
    proto = _local_box(pymupdf.Point(0, 0), w, h, ux, uy)
    shape = hit.shape if hit is not None else None
    if hit is not None and shape is None and not data["scan"]:
        # a box the finder did not keep (drawn tight round the letters: the word's box sticks out of it)
        wd = hit.word
        for k in (0.0, 0.15):
            shape = _enclosure(wd + (0, k * wd.height, 0, -k * wd.height), _paths(doc_id, version, doc, pno))
            if shape is not None and shape.rect.contains((wd.tl + wd.br) / 2):
                break
            shape = None
    if hit is None:
        c = (ref.tl + ref.br) / 2
    else:
        r = _place_next(doc_id, version, doc, pno, shape.rect if shape is not None else hit.rect,
                        pymupdf.Rect(0, 0, proto.width, proto.height), side)
        c = (r.tl + r.br) / 2
    ops = pdf_symbols.draw(kind, c, w, h, ux, uy, sym, size_txt, color, width, rot,
                           _squeeze_of(hit) if hit else 0.85, _centered_text, _frame(page))
    box = _local_box(c, w, h, ux, uy)
    if not data["scan"]:
        ops = _side_letters(ops, [r for r, _ in data["words"]], _paths(doc_id, version, doc, pno), page)
    if shape is not None:
        # joined to the symbol it was added to by a short wire, as the drawing's own symbols are joined,
        # so it does not float on its own
        ops = _link_wire(shape.rect, box, color, width) + ops
    return box, ops


def _link_wire(ref: pymupdf.Rect, box: pymupdf.Rect, color: tuple[float, float, float],
               width: float) -> list[dict[str, Any]]:
    """A straight wire from the middle of ref's side to the facing side of box (they sit in a line)."""
    rc, bc = (ref.tl + ref.br) / 2, (box.tl + box.br) / 2
    if abs(bc.x - rc.x) >= abs(bc.y - rc.y):
        a = pymupdf.Point(ref.x1 if bc.x > rc.x else ref.x0, bc.y)
        b = pymupdf.Point(box.x0 if bc.x > rc.x else box.x1, bc.y)
        if not ref.y0 <= bc.y <= ref.y1:
            return []
    else:
        a = pymupdf.Point(bc.x, ref.y1 if bc.y > rc.y else ref.y0)
        b = pymupdf.Point(bc.x, box.y0 if bc.y > rc.y else box.y1)
        if not ref.x0 <= bc.x <= ref.x1:
            return []
    if abs(a - b) < 0.3:
        return []
    return [{"op": "line", "p1": tuple(a), "p2": tuple(b), "color": color, "width": width}]


def _ink(c: tuple[float, float, float]) -> tuple[float, float, float]:
    """A new symbol is never drawn in white (it would only paint over the drawing)."""
    return (0, 0, 0) if min(c) > 0.8 else c


def _symbol_of(t: Target) -> tuple[str, dict[str, Any]]:
    """Shape and drawing details of a symbol target (a text target is drawn as plain text in a box)."""
    if t.kind != "symbol":
        return "box", {"token": t.text}
    info = registry.get().symbol_info(t.text)
    if info is None:
        return "box", {"token": _token_for(t)}
    extra = {"key": info.key, "aspect": registry.get().custom_symbol(info.key).get("aspect", 1.0)} \
        if info.shape == "custom" else {}
    return info.shape, {"token": info.tokens[0] if info.tokens else "", "lid": info.lid,
                        "letters": list(info.letters), "label": info.label or "", "rating": t.rating,
                        "prefix": info.prefix or "", **extra}


def _frame(page: pymupdf.Page) -> tuple[pymupdf.Point, pymupdf.Point]:
    """Page directions of screen-right and screen-down."""
    return pymupdf.Point(*_view_dir(page, 1, 0)), pymupdf.Point(*_view_dir(page, 0, 1))


def _local_box(c: pymupdf.Point, w: float, h: float, ux: pymupdf.Point, uy: pymupdf.Point) -> pymupdf.Rect:
    a, b = c + ux * (w / 2) + uy * (h / 2), c - ux * (w / 2) - uy * (h / 2)
    return pymupdf.Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))


_BODY = {"lamp": 0.7, "lamps": 0.7, "selector": 0.6, "split": 0.9}   # body height / normal symbol size


def _normal_size(h: Hit) -> float:
    """The normal symbol size (a meter circle's diameter) on this drawing, from the found symbol."""
    r = h.shape.rect if h.shape else h.rect
    if h.shape and h.shape.kind == "lamps":
        return min(r.width, r.height) / (0.7 + 2 * 0.65 * 0.7)
    if h.shape and h.shape.kind == "lamp":
        return r.height / (0.7 * 2.3)
    if h.shape and h.shape.kind == "rect" and max(r.width, r.height) >= 2.2 * max(min(r.width, r.height), 0.01):
        return max(r.width, r.height) / 0.75        # a thin fuse: its length is 0.75 of the normal size
    return min(r.width, r.height) / _BODY.get(h.shape.kind if h.shape else "", 1.0)


def _a(noun: str) -> str:
    return ("an " if noun[:1] in "aeiou" else "a ") + noun


def _is_label(t: Target, h: Hit) -> bool:
    """The found text is a whole label (or the name of a device found by its label), not a word
    inside a longer note."""
    if h.shape is not None or t.of:
        return True
    return h.span is not None and h.span.text.strip().lower() == t.text.strip().lower()


def _rect_gap(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    dx = max(a.x0 - b.x1, b.x0 - a.x1, 0.0)
    dy = max(a.y0 - b.y1, b.y0 - a.y1, 0.0)
    return math.hypot(dx, dy)


# devices drawn with their name written beside them: found by the name, then the body next to it
BODY_BESIDE = ("bump", "coil", "zct", "ats", "interlock", "contactor", "tapoff", "photocell", "cartridge", "dot",
               "plugin", "custom")
BOX_BODY = ("ats", "tapoff", "cartridge", "custom")          # their body is a closed box
SMALL_BODY = ("dot",)                              # a body smaller than the letters (BI connector dot)
LINE_BODY = ("interlock",)                         # a body of plain straight lines
HALF_BODY = ("bump", "coil", "zct", "plugin")      # drawn on one side of the wire: mirrored over it


def _label_body(page: pymupdf.Page, label: pymupdf.Rect, size: float,
                paths: list[dict[str, Any]], kind: str = "bump") -> Shape | None:
    """The device a label names (breaker bump, CT / ZCT coil): a short curve drawn just left of the
    label on screen (the wire runs down its flat side, the name is written to its right). Returned
    mirrored over the wire, so the wire runs through the middle of the box."""
    sx = pymupdf.Point(*_view_dir(page, 1, 0))
    lc = (label.tl + label.br) / 2

    def left_of_label(r: pymupdf.Rect) -> bool:
        c = (r.tl + r.br) / 2
        return (c - lc).x * sx.x + (c - lc).y * sx.y < 0

    # curved pieces near the label; a coil is often two or three small arcs that touch: join them
    boxes, small = kind in BOX_BODY, kind in SMALL_BODY
    least = 1 if kind in LINE_BODY else 3
    near = [p for p in paths if (boxes or not p["re"]) and (p["n"] >= least or p["re"]) and not p["rect"].intersects(label)
            and max(p["rect"].width, p["rect"].height) <= 3.5 * size]
    pieces = [p for p in near if _rect_gap(p["rect"], label) <= 1.0 * size and left_of_label(p["rect"])]
    if not pieces and kind == "bump":
        # a busduct tap-off: "63A TPN MCCB" written left of its box, the breaker bump inside the box on the
        # wire that leaves the riser sideways
        pieces = [p for p in near if _rect_gap(p["rect"], label) <= 2.0 * size and not left_of_label(p["rect"])]
    groups: list[tuple[pymupdf.Rect, dict[str, Any]]] = []
    for p in sorted(pieces, key=lambda p: _rect_gap(p["rect"], label)):
        for i, (gr, g0) in enumerate(groups):
            if _rect_gap(gr, p["rect"]) <= 0.3:
                groups[i] = (gr | p["rect"], g0)
                break
        else:
            groups.append((pymupdf.Rect(p["rect"]), p))
    best: tuple[float, dict[str, Any]] | None = None
    for r, p in groups:
        long_, short = max(r.width, r.height), min(r.width, r.height)
        # an arc / coil is taller than wide; a CT may also be a small circle on the wire (type 3)
        if not ((0.15 if small else 0.6) * size <= long_ <= 3.5 * size
                and (0.15 if not boxes else 0.3) * long_ <= short <= (1.05 if not boxes else 1.0 / 0.3) * long_):
            continue
        gap = _rect_gap(r, label)
        if best is None or gap < best[0]:
            best = (gap, {**p, "rect": r})
    if best is None:
        return None
    p = best[1]
    r = pymupdf.Rect(p["rect"])
    if kind not in HALF_BODY:
        return Shape(r, "body", _rgb(p["color"]), p["width"])
    a, b = p["pts"][0], p["pts"][-1]
    if p["n"] >= 3 and abs(a.y - b.y) < 0.15 * max(r.width, 0.1) and r.width > r.height:
        # a bump on a sideways wire (its two ends on one level): mirrored over that wire
        dy = r.y1 - a.y if abs(r.y0 - a.y) < abs(r.y1 - a.y) else a.y - r.y0
        return Shape(pymupdf.Rect(r.x0, a.y - dy, r.x1, a.y + dy), "body", _rgb(p["color"]), p["width"])
    w = abs(r.width * sx.x) + abs(r.height * sx.y)   # its depth on screen-right
    return Shape(r | (r + (-sx.x * w, -sx.y * w, -sx.x * w, -sx.y * w)), "body", _rgb(p["color"]), p["width"])


def _rating_rx(key: str) -> re.Pattern[str] | None:
    info = registry.get().symbol_info(key)
    if info is None:
        return None
    own = [re.escape(t) for t in [*info.tokens, *(info.label.split() if info.label else []),
                                  *([info.prefix] if info.prefix else [])]]
    pats = [*info.rating, *own]
    return re.compile("|".join(f"(?:{x})" for x in pats), re.I) if pats else None


def _rating_text(key: str, near: pymupdf.Rect, size: float, data: dict[str, Any],
                 own: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """Text written beside a symbol that belongs to it: its rating and name ("63AF/ 63AT TPN MCCB",
    "0-1500A", "2A", "1500/5A CT CL0.5 15VA"). Starts from such text right next to the symbol, then
    follows the lines stacked over / under it. Only words that fit the symbol's own rating patterns
    (config/components.yaml) are taken, so a neighbour's label stays."""
    rx = _rating_rx(key)
    if rx is None:
        return []

    def fits(sp: Span) -> bool:
        words = [w.strip(",;") for w in sp.text.split()]
        return bool(words) and all(w and rx.fullmatch(w) for w in words)

    def mine(r: pymupdf.Rect) -> bool:
        return any(abs(r & o) > 0.5 * abs(r) for o in own)   # the found word itself, not a line holding it

    def stacked(a: Span, b: Span) -> bool:
        if a.dir[1] == 0:
            return abs(a.rect.x0 - b.rect.x0) <= 0.8 * size or abs(a.rect.x1 - b.rect.x1) <= 0.8 * size
        return abs(a.rect.y0 - b.rect.y0) <= 0.8 * size or abs(a.rect.y1 - b.rect.y1) <= 0.8 * size

    spans = [sp for sp in data["spans"] if not mine(sp.rect) and fits(sp)]
    taken = [i for i, sp in enumerate(spans) if _rect_gap(sp.rect, near) <= 0.9 * size]
    queue = list(taken)
    while queue:
        a = spans[queue.pop()]
        for i, sp in enumerate(spans):
            if i not in taken and _rect_gap(sp.rect, a.rect) <= 0.4 * size and stacked(a, sp):
                taken.append(i)
                queue.append(i)
    return [pymupdf.Rect(spans[i].rect) for i in taken]


def _device_hit(doc_id: str, version: int, doc: pymupdf.Document, h: Hit, key: str) -> Hit:
    """The whole device a hit stands for: its rating text too, and for a device found by the name
    written beside it (MCCB, ZCT, CT), the drawn body next to that name."""
    data = _content(doc_id, version, doc, h.page)
    rating = _rating_text(key, h.rect | h.word, h.size, data, [h.word, *h.extra_words])
    out = Hit(h.page, pymupdf.Rect(h.rect), pymupdf.Rect(h.word), h.text, h.span, h.shape, h.rotate, h.size,
              h.color, [*h.extra_words, *rating])
    if h.shape is None and not data["scan"] and registry.get().symbol_shape(key) in BODY_BESIDE:
        block = pymupdf.Rect(h.word)
        for r in rating:
            block |= r
        body = _label_body(doc[h.page], block, h.size, _paths(doc_id, version, doc, h.page),
                           registry.get().symbol_shape(key))
        if body is not None:
            out.rect, out.shape = pymupdf.Rect(body.rect), body
    return out


def _close_wire(ends: list[tuple[pymupdf.Point, dict[str, Any], str]], straight: bool = False) -> list[dict[str, Any]]:
    """A device taken out of a wire (breaker bump): join the wire again where it was.
    straight: only when the two ends are in line (a wire passing through the symbol)."""
    pairs = {"top": "bottom", "left": "right"}
    for a, b in pairs.items():
        e1 = [e for e in ends if e[2] == a]
        e2 = [e for e in ends if e[2] == b]
        if len(e1) == 1 and len(e2) == 1:
            q1, q2 = e1[0][0], e2[0][0]
            if straight and abs((q1.x - q2.x) if a == "top" else (q1.y - q2.y)) > 1.5:
                continue
            p = e1[0][1]
            return [{"op": "line", "p1": tuple(e1[0][0]), "p2": tuple(e2[0][0]),
                     "color": _rgb(p["color"]) if p["color"] else (0, 0, 0), "width": p["width"] or 0.5}]
    return []


def _all_of(h: Hit) -> pymupdf.Rect:
    box = h.rect | h.word
    for r in h.extra_words:
        box |= r
    return box


_METER_SIZE: dict[tuple[str, int, int], float | None] = {}


def _meter_size(doc_id: str, version: int, doc: pymupdf.Document, pno: int) -> float | None:
    """Diameter of the meter circles already on this page, so a new one matches them."""
    k = (doc_id, version, pno)
    if k not in _METER_SIZE:
        if len(_METER_SIZE) > 200:
            _METER_SIZE.clear()
        _METER_SIZE[k] = _meter_size_of(doc_id, version, doc, pno)
    return _METER_SIZE[k]


def _meter_size_of(doc_id: str, version: int, doc: pymupdf.Document, pno: int) -> float | None:
    sizes = []
    for key in ("ammeter", "voltmeter"):
        if key in SYMBOLS:
            sizes += [min(h.rect.width, h.rect.height) for h in _find(doc_id, version, doc, [pno], symbol(key), None)
                      if h.shape is not None and h.shape.kind == "circle"]
    return statistics.median(sizes) if sizes else None


def _swap_device(doc_id: str, version: int, doc: pymupdf.Document, h: Hit, key: str | None, new: Target,
                 scan: bool) -> tuple[pymupdf.Rect, pymupdf.Rect, list[dict[str, Any]]]:
    """Erase a device with its rating text (key: which symbol it is; None for a plain text label) and
    draw the whole new symbol in its place. Returns (old box, new box, ops)."""
    hit = _device_hit(doc_id, version, doc, h, key) if key else h
    d = None
    if hit.shape is None or hit.shape.kind == "body":   # found by its name: size it like the page's meters
        d = _meter_size(doc_id, version, doc, h.page) or (min(hit.rect.width, hit.rect.height) if hit.shape
                                                           else 1.3 * h.size)
    box, ops = _swap_symbol(doc_id, version, doc, hit, new, scan, d=d)
    return _all_of(hit), box, ops


def _swap_symbol(doc_id: str, version: int, doc: pymupdf.Document, h: Hit, new: Target,
                 scan: bool, d: float | None = None) -> tuple[pymupdf.Rect, list[dict[str, Any]]]:
    """Replace a whole symbol: erase its outline and letters, draw the new symbol (its own shape) on
    the same centre, and stretch any wire that ended on the old outline to meet the new one.
    d: the normal symbol size to draw it at (default: from the old symbol)."""
    page = doc[h.page]
    old = pymupdf.Rect(h.shape.rect if h.shape else h.rect)
    pad = _sym_pad(h)
    paths = _paths(doc_id, version, doc, h.page)
    data = _content(doc_id, version, doc, h.page)
    ops = _erase_symbol(h, scan, data, paths)
    d = d or _normal_size(h)
    ms = _meter_size(doc_id, version, doc, h.page)
    if ms:
        # the size of the drawing's own symbols: a thin fuse or a small dot found in its place must not make
        # the new symbol tiny, nor a big box make it huge
        d = min(max(d, 0.9 * ms), 1.3 * ms)
    size_txt = h.size if h.shape else max(h.size, d / 2.4)
    kind, sym = _symbol_of(new)
    if kind in ("circle", "meters") and not (h.shape and h.shape.kind in ("circle", "meters")):
        # a meter drawn in place of a box / text (DM box -> A A A): size its circles like the page's
        # meters, never smaller than the letters around it, so it does not come out tiny
        # (the page's own meters set it exactly when there are any)
        d = ms if ms else max(d, 2.2 * size_txt)
    w, ht = pdf_symbols.size(kind, sym, d, size_txt)
    ux, uy = _frame(page)
    row = h.shape is not None and h.shape.kind == "meters"
    ends = [] if scan else _wire_ends(paths, old, pad, anywhere=row)
    if not scan and not row:
        # a short wire into the symbol lies wholly in the erase margin and goes with it (the stub from a
        # busduct riser's dot to a tap-off breaker): draw it again, and join the new symbol to it
        stubs = _stub_wires(paths, old, pad, ends)
        ops += [o for o, _ in stubs] + _keep_outside(paths, old, pad)
        ends += [e for _, e in stubs]
    jogs: list[dict[str, Any]] = []
    if row:
        # a wire that left a meter of the row sideways (top / bottom of an end circle): run it to
        # the row's centre line, then along that line to the new symbol
        oc = (old.tl + old.br) / 2
        across_x = old.width >= old.height
        for i, (q, p, side) in enumerate(ends):
            if side in (("top", "bottom") if across_x else ("left", "right")):
                q2 = pymupdf.Point(q.x, oc.y) if across_x else pymupdf.Point(oc.x, q.y)
                jogs.append({"op": "line", "p1": tuple(q), "p2": tuple(q2), "color": _rgb(p["color"]) if p["color"]
                             else (0, 0, 0), "width": p["width"] or 0.5})
                side2 = (("left" if q.x < oc.x else "right") if across_x else ("top" if q.y < oc.y else "bottom"))
                ends[i] = (q2, {**p, "jogged": True}, side2)
    for o in ops:  # a box that was drawn touching the old symbol gets a short wire to the new one
        if o["op"] == "line" and "restore_from" in o:
            a, b = pymupdf.Point(o["p1"]), pymupdf.Point(o["p2"])
            dist = {"left": abs(a.x - old.x0), "right": abs(a.x - old.x1), "top": abs(a.y - old.y0),
                    "bottom": abs(a.y - old.y1)}
            side = min(dist, key=dist.__getitem__)
            if (side in ("left", "right")) == (abs(a.x - b.x) < 0.5):  # the line runs along that side
                ends.append(((a + b) / 2, {"color": None, "width": o["width"], "restore_from": o["restore_from"]},
                             side))
    if kind in pdf_symbols.INLINE:  # lay a fuse / breaker along the wires that came into the old symbol
        across = sum(1 for _, _, side in ends if side in ("left", "right"))
        down = sum(1 for _, _, side in ends if side in ("top", "bottom"))
        axis = ux if pdf_symbols.INLINE[kind] == "u" else uy        # the symbol's own wire direction
        along_x = abs(axis.x) > 0.5
        sideways = across > 0 and across >= down          # a tie (a meter at a corner): the row's wire
        if (sideways and not along_x) or (not sideways and down > 0 and along_x):
            ux, uy = uy, -ux                                         # turn the symbol a quarter
    c = (old.tl + old.br) / 2
    if kind in pdf_symbols.INLINE:
        # a device in a wire sits ON that wire: centred on the wire ends that came into the old symbol
        # (an old bump's box is off to one side of the wire), between them along it
        axis = ux if pdf_symbols.INLINE[kind] == "u" else uy
        if abs(axis.x) > 0.5:     # the wire runs across the page
            on = [q for q, _, s in ends if s in ("left", "right")]
            if on:
                c = pymupdf.Point(c.x, statistics.median(q.y for q in on))
            if len({s for q, _, s in ends if s in ("left", "right")}) == 2:
                c = pymupdf.Point((min(q.x for q in on) + max(q.x for q in on)) / 2, c.y)
        else:
            on = [q for q, _, s in ends if s in ("top", "bottom")]
            if on:
                c = pymupdf.Point(statistics.median(q.x for q in on), c.y)
            if len({s for q, _, s in ends if s in ("top", "bottom")}) == 2:
                c = pymupdf.Point(c.x, (min(q.y for q in on) + max(q.y for q in on)) / 2)
        if kind not in pdf_symbols.THROUGH and on:
            # it fits between the wire ends, so no piece of the old wire runs on over it (nothing is
            # painted over: the wire really stops at the symbol, as on a drawing made that way)
            across = abs(axis.x) > 0.5
            b = _local_box(c, w, ht, ux, uy)
            length = b.width if across else b.height
            lo = min(q.x if across else q.y for q in on)
            hi = max(q.x if across else q.y for q in on)
            if len(on) >= 2 and hi - lo > 0.5:
                if length > hi - lo:
                    k = max((hi - lo) / length, 0.5)
                    w, ht = pdf_symbols.size(kind, sym, d * k, size_txt)
            else:
                # one wire end: the symbol starts there and runs on away from it
                q = on[0]
                side = next(s for p, _, s in ends if p is q)
                shift = {"top": q.y - b.y0, "bottom": q.y - b.y1, "left": q.x - b.x0, "right": q.x - b.x1}[side]
                if (side in ("top", "left") and shift > 0) or (side in ("bottom", "right") and shift < 0):
                    c = pymupdf.Point(c.x + shift, c.y) if across else pymupdf.Point(c.x, c.y + shift)
    box = _local_box(c, w, ht, ux, uy)
    if kind not in pdf_symbols.INLINE:
        # a symbol bigger than the old one: find a free spot; if there is none, try it a bit smaller.
        # Wires into it from one side only (a meter hung off a box): it keeps that side where the old
        # one had it and grows away from the wire, never back over it
        fed = {s for _, _, s in ends}
        hold = next(iter(fed)) if len(fed) == 1 else None
        tries = []
        for k in ((1.0, 0.9) if kind == "meters" else (1.0, 0.85)):   # never much smaller than the rest   # a row of 3 small circles vanishes
            wk, hk = pdf_symbols.size(kind, sym, d * k, size_txt * max(k, 0.8))
            b0 = _local_box(c, wk, hk, ux, uy)
            if hold is not None:
                dx = {"left": old.x0 - b0.x0, "right": old.x1 - b0.x1}.get(hold, 0.0)
                dy = {"top": old.y0 - b0.y0, "bottom": old.y1 - b0.y1}.get(hold, 0.0)
                b0 = b0 + (dx, dy, dx, dy)
            spot, score = _clear_spot(b0, old, pad, d,
                                       [(r, t) for r, t in data["words"] if not _erased_word(r, h)], paths,
                                       hold=hold)
            tries.append((score + 0.01 * (1 - k), k, wk, hk, spot))
            if score < 0.5:
                break
        _, k, w, ht, box = min(tries, key=lambda t: t[0])
        size_txt *= max(k, 0.8)
        c = (box.tl + box.br) / 2
    color = _ink(h.shape.color) if h.shape else (0, 0, 0)
    width = h.shape.width if h.shape else 0.6
    # its letters read level on screen, like the drawing's own text (a fuse found standing on a wire gives
    # no text direction of its own)
    level = _rotate_of(_view_dir(page, 1, 0))
    drawn = pdf_symbols.draw(kind, c, w, ht, ux, uy, sym, size_txt, color, width, level, _squeeze_of(h),
                             _centered_text, _frame(page))
    ops_before = len(ops)
    if kind in pdf_symbols.THROUGH:
        # the wire runs straight through this symbol: a wire coming from the side meets that line
        bc = (box.tl + box.br) / 2
        wire_x = abs(uy.x) > 0.5                      # the symbol's own wire runs across the page
        perp = ("top", "bottom") if wire_x else ("left", "right")
        line = pymupdf.Rect(box.x0, bc.y, box.x1, bc.y) if wire_x else pymupdf.Rect(bc.x, box.y0, bc.x, box.y1)
        ops += jogs + _bridge_wires([e for e in ends if e[2] not in perp], box, False, color, width)
        ops += _bridge_wires([e for e in ends if e[2] in perp], line, False, color, width)
    else:
        ops += jogs + _bridge_wires(ends, box, kind in pdf_symbols.ROUND, color, width)
    # the name goes where it covers nothing: the page's text and lines, and the wires just drawn to the symbol
    gone = old + (-0.5 - pad, -0.5 - pad, 0.5 + pad, 0.5 + pad)
    drawn_wires = [{"rect": pymupdf.Rect(pymupdf.Point(o["p1"]), pymupdf.Point(o["p2"])).normalize()
                   + (-0.3, -0.3, 0.3, 0.3), "n": 1}
                   for o in ops[ops_before:] + ops[:ops_before] if o["op"] == "line" and o["color"] != (1, 1, 1)]
    kept_words = [r for r, _ in data["words"] if not _erased_word(r, h)]
    kept_paths = [p for p in paths if not gone.contains(p["rect"])] + drawn_wires
    ops += _place_names(_side_letters(drawn, kept_words, kept_paths, page), box, kept_words, kept_paths, page)
    return box, ops


def _erased_word(r: pymupdf.Rect, h: Hit) -> bool:
    c = (r.tl + r.br) / 2
    return any((w + (-0.5, -0.5, 0.5, 0.5)).contains(c) for w in [h.word, *h.extra_words])


def _name_spot(o: dict[str, Any], k: float, so: pymupdf.Point, sbox: pymupdf.Rect, s_words: list[pymupdf.Rect],
               s_paths: list[tuple[pymupdf.Rect, int]], placed: list[pymupdf.Rect], inv: pymupdf.Matrix
               ) -> tuple[dict[str, Any], pymupdf.Rect, float]:
    """The best place for a name at k times its size (screen space): (text op moved there, its box, overlap)."""
    size = o["size"] * k
    tw = pymupdf.get_text_length(o["text"], fontname=FONT, fontsize=size) * float(o.get("squeeze", 1.0))
    r = pymupdf.Rect(so.x, so.y - 0.75 * size, so.x + tw, so.y + 0.22 * size)
    g = 0.35 * size
    bc = (sbox.tl + sbox.br) / 2
    w, ht = r.width, r.height
    cands = [(0.0, r),
             (0.01, pymupdf.Rect(sbox.x1 + g, bc.y - ht / 2, sbox.x1 + g + w, bc.y + ht / 2)),
             (0.02, pymupdf.Rect(bc.x - w / 2, sbox.y0 - g - ht, bc.x + w / 2, sbox.y0 - g)),
             (0.03, pymupdf.Rect(sbox.x0 - g - w, bc.y - ht / 2, sbox.x0 - g, bc.y + ht / 2)),
             (0.04, pymupdf.Rect(bc.x - w / 2, sbox.y1 + g, bc.x + w / 2, sbox.y1 + g + ht))]
    # a long name: also flush with either side of the symbol, above and below it
    for i, (x0, y0) in enumerate(((sbox.x1 - w, sbox.y1 + g), (sbox.x0, sbox.y1 + g),
                                  (sbox.x1 - w, sbox.y0 - g - ht), (sbox.x0, sbox.y0 - g - ht))):
        cands.append((0.05 + 0.01 * i, pymupdf.Rect(x0, y0, x0 + w, y0 + ht)))
    # still crowded: slide it along above / below the symbol
    for j, f in enumerate((-1.0, -0.75, -0.5, 0.5, 0.75, 1.0)):
        for y0 in (sbox.y1 + g, sbox.y0 - g - ht):
            cands.append((0.2 + 0.01 * j, pymupdf.Rect(bc.x - w / 2 + f * w, y0, bc.x + w / 2 + f * w, y0 + ht)))
    area = pymupdf.Rect(sbox.x0 - 3 * w, sbox.y0 - 4 * ht, sbox.x1 + 3 * w, sbox.y1 + 4 * ht)
    # (a word box far bigger than a word is a broken font's glyph run, not text on the drawing)
    near_w = [x + (-0.3, -0.3, 0.3, 0.3) for x in s_words if x.intersects(area)
              and x.width < max(60.0, 6 * w) and x.height < 4 * ht] + placed
    near_p = [x + (-0.8, -0.8, 0.8, 0.8) for x, n in s_paths if x.intersects(area)
              and (n == 1 or max(x.width, x.height) < 4 * ht)]

    def score(c: pymupdf.Rect) -> float:
        # covering text counts most, then the symbol itself, then lines (a wire under a name)
        on_text = sum(abs(c & x) for x in near_w if c.intersects(x))
        on_lines = sum(abs(c & x) for x in near_p if c.intersects(x))
        on_self = abs(c & sbox) if c.intersects(sbox) else 0.0
        return 3 * on_text + 3 * on_self + 3 * on_lines

    best = min(cands, key=lambda t: score(t[1]) + t[0] * max(1.0, w * ht))
    nr = best[1]
    if not (best[0] != 0.0 and score(nr) < score(r) - 0.05 * w * ht):
        nr = r
    d = pymupdf.Point(nr.x0 - r.x0, nr.y0 - r.y0) * inv - pymupdf.Point(0, 0) * inv
    moved = {**o, "size": size, "origin": (o["origin"][0] + d.x, o["origin"][1] + d.y)}
    return moved, nr, score(nr)


def _side_letters(ops: list[dict[str, Any]], words: list[pymupdf.Rect], paths: list[dict[str, Any]],
                  page: pymupdf.Page) -> list[dict[str, Any]]:
    """Letters drawn under a row of lamps (L1 L2 L3) go over it instead, all together, when under it they
    would run into the drawing's own text and lines."""
    group = [o for o in ops if o["op"] == "text" and "alt" in o]
    if not group:
        return ops
    mat = page.rotation_matrix
    s_words = [w * mat + (-0.3, -0.3, 0.3, 0.3) for w in words]
    s_paths = [p["rect"] * mat + (-0.5, -0.5, 0.5, 0.5) for p in paths]

    def cover(origin: Any, o: dict[str, Any]) -> float:
        q = pymupdf.Point(origin) * mat
        tw = pymupdf.get_text_length(o["text"], fontname=FONT, fontsize=o["size"]) * float(o.get("squeeze", 1.0))
        r = pymupdf.Rect(q.x, q.y - 0.75 * o["size"], q.x + tw, q.y + 0.22 * o["size"])
        return (3 * sum(abs(r & x) for x in s_words if r.intersects(x))
                + sum(abs(r & x) for x in s_paths if r.intersects(x)))

    here = sum(cover(o["origin"], o) for o in group)
    there = sum(cover(o["alt"], o) for o in group)
    flip = there < 0.5 * here
    out = []
    for o in ops:
        if o["op"] == "text" and "alt" in o:
            o = {k: v for k, v in o.items() if k != "alt"}
            if flip:
                o["origin"] = next(g["alt"] for g in group if g["origin"] == o["origin"])
        out.append(o)
    return out


def _place_names(ops: list[dict[str, Any]], box: pymupdf.Rect, words: list[pymupdf.Rect],
                 paths: list[dict[str, Any]], page: pymupdf.Page | None = None) -> list[dict[str, Any]]:
    """A new symbol's name goes where it is written (right of it, or above on a sideways wire) unless that
    covers other text or lines of the drawing: then to the free side (right, above, left, below, or slid
    along above / below) that covers the least, so names never run over their neighbours. Worked out on
    screen, so a rotated page is handled the same way."""
    mat = page.rotation_matrix if page is not None else pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    inv = ~mat
    level = _rotate_of(_view_dir(page, 1, 0)) if page is not None else 0   # text that reads level on screen
    sbox = box * mat
    s_words = [w * mat for w in words]
    s_paths = [(p["rect"] * mat, p["n"]) for p in paths]
    out = []
    placed: list[pymupdf.Rect] = []
    for o in ops:
        if o["op"] != "text" or not o.get("name") or o.get("rotate", 0) != level:
            out.append(o)
            continue
        so = pymupdf.Point(o["origin"]) * mat
        best_o, best_r, best_s = o, None, None
        for k in (1.0, 0.85, 0.7):     # no free place for the full size: a slightly smaller name
            ok, rr, sc = _name_spot(o, k, so, sbox, s_words, s_paths, placed, inv)
            if best_s is None or sc < best_s - 1e-6:
                best_o, best_r, best_s = ok, rr, sc
            if sc <= 0.05 * rr.width * rr.height:
                break
        o, r = best_o, best_r
        placed.append(r)
        out.append(o)
    return out


def _stub_wires(paths: list[dict[str, Any]], old: pymupdf.Rect, pad: float,
                ends: list[tuple[pymupdf.Point, dict[str, Any], str]]
                ) -> list[tuple[dict[str, Any], tuple[pymupdf.Point, dict[str, Any], str]]]:
    """Straight wire pieces the erase takes with the symbol although they are not part of it: one end on
    the old outline (middle of a side), the rest outside it. Returns (line to draw again, its wire end)."""
    gone = old + (-0.5 - pad, -0.5 - pad, 0.5 + pad, 0.5 + pad)
    tol = max(1.5, 0.12 * max(old.width, old.height))
    out: list[tuple[dict[str, Any], tuple[pymupdf.Point, dict[str, Any], str]]] = []
    for p in paths:
        if p["n"] != 1 or p["re"] or len(p["pts"]) != 2 or not gone.contains(p["rect"]):
            continue
        a, b = p["pts"]
        if not _joined(b, p, paths) and not _joined(a, p, paths):
            continue                       # loose at both ends: a dash of a trip link, not a wire
        if abs(a.x - b.x) > 0.3 and abs(a.y - b.y) > 0.3:
            continue                       # a wire runs straight across or down
        for q, far in ((a, b), (b, a)):
            if not (old + (-tol, -tol, tol, tol)).contains(q) or (old + (tol, tol, -tol, -tol)).contains(q):
                continue
            if (old + (0.5, 0.5, -0.5, -0.5)).contains(far) or abs(far - q) < 1.0:
                continue                   # not leaving the symbol: a line of the symbol itself
            dist = {"left": abs(q.x - old.x0), "right": abs(q.x - old.x1), "top": abs(q.y - old.y0),
                    "bottom": abs(q.y - old.y1)}
            side = min(dist, key=dist.__getitem__)
            outward = {"left": far.x < q.x, "right": far.x > q.x, "top": far.y < q.y, "bottom": far.y > q.y}[side]
            along = ((q.y - old.y0) / max(old.height, 0.01) if side in ("left", "right")
                     else (q.x - old.x0) / max(old.width, 0.01))
            if not outward or not 0.2 <= along <= 0.8 or any(abs(q - x) < 0.5 for x, _, _ in ends) \
                    or not _joined(far, p, paths, wire=True):
                continue
            col = _rgb(p["color"]) if p["color"] else (0, 0, 0)
            out.append(({"op": "line", "p1": tuple(far), "p2": tuple(q), "color": col, "width": p["width"] or 0.5,
                         "fixed": True},
                        (q, p, side)))
            break
    return out


def _joined(q: pymupdf.Point, own: dict[str, Any], paths: list[dict[str, Any]], wire: bool = False) -> bool:
    """Another drawn path starts / ends at q, or runs through it (a riser's dot, a wire's corner).
    wire: only a real wire or junction counts, not another short dash (the corner of a dashed trip link)."""
    for p in paths:
        if p is own or not (p["rect"] + (-0.4, -0.4, 0.4, 0.4)).contains(q):
            continue
        if wire and p["n"] == 1 and max(p["rect"].width, p["rect"].height) < 6.0:
            continue
        if any(abs(q - x) < 0.4 for x in p["pts"]) or p["rect"].width < 1.0 or p["rect"].height < 1.0:
            return True
        r = p["rect"]
        if (p["re"] or p["n"] >= 3) and min(abs(q.x - r.x0), abs(q.x - r.x1), abs(q.y - r.y0), abs(q.y - r.y1)) < 0.4:
            return True        # on the side of a box (a meter hung off a relay box)
    return False


def _keep_outside(paths: list[dict[str, Any]], old: pymupdf.Rect, pad: float) -> list[dict[str, Any]]:
    """Parts of the drawing next to the symbol lie in the erase margin and go with it (a riser's junction dot,
    the sides of a neighbour box such as S/T): draw them again. Loose dashes (a trip link to the old device)
    stay erased."""
    gone = old + (-0.5 - pad, -0.5 - pad, 0.5 + pad, 0.5 + pad)
    # circles that stay (a neighbour lamp): the rays round them and the lines between them stay too
    rings = [p["rect"] + (-1.0, -1.0, 1.0, 1.0) for p in paths
             if (p["curve"] or p["n"] >= 6) and 0.6 <= p["rect"].width / max(p["rect"].height, 0.01) <= 1.6
             and not gone.contains(p["rect"]) and not old.intersects(p["rect"])
             and max(p["rect"].width, p["rect"].height) < 4 * max(old.width, old.height, 1.0)]
    out: list[dict[str, Any]] = []
    for p in paths:
        r = p["rect"]
        inside = gone.contains(r) or (p["n"] == 1 and p["pts"] and all(gone.contains(q) for q in p["pts"]))
        if not inside or r.intersects(old + (0.3, 0.3, -0.3, -0.3)) or p["re"] or p["filled"]:
            continue
        if old.intersects(r + (-0.6, -0.6, 0.6, 0.6)):
            continue                       # touches the old symbol: a wire stub (_stub_wires) or part of it
        if p["n"] == 1 and not (_joined(p["pts"][0], p, paths) and _joined(p["pts"][-1], p, paths)) \
                and not any(g.contains(q) for g in rings for q in (p["pts"][0], p["pts"][-1])):
            continue                       # a loose dash (trip link to the old device): it goes with it
        col = _rgb(p["color"]) if p["color"] else (0, 0, 0)
        pts = p["pts"]
        lw = p["width"] or 0.5
        if p["n"] >= 2 and max(r.width, r.height) < 3.0:
            # a junction dot (drawn as a tiny outline, it reads solid): drawn again filled, its own size
            out.append({"op": "poly", "pts": [tuple(q) for q in pts[::2]] + [tuple(pts[-1])], "closed": True,
                        "fill": True, "ink": True, "color": col, "width": lw, "fixed": True})
        out += [{"op": "line", "p1": tuple(pts[i]), "p2": tuple(pts[i + 1]), "color": col, "width": lw,
                 "cap": 1, "fixed": True} for i in range(0, len(pts) - 1, 2)]
    return out


def _wire_ends(paths: list[dict[str, Any]], old: pymupdf.Rect, pad: float,
               anywhere: bool = False) -> list[tuple[pymupdf.Point, dict[str, Any], str]]:
    """Wire ends that stop on the old symbol's outline: (point, path, side). Only ends near the middle
    of a side count, so the corners of a box drawn right next to it are not taken for wires
    (anywhere: a row of meters, where a wire can leave any of its circles)."""
    gone = old + (-0.5 - pad, -0.5 - pad, 0.5 + pad, 0.5 + pad)
    tol = max(1.5, 0.12 * (min if anywhere else max)(old.width, old.height))
    out: list[tuple[pymupdf.Point, dict[str, Any], str]] = []
    for p in paths:
        if gone.contains(p["rect"]):
            continue  # part of the old symbol: erased
        for q in p["pts"]:
            if not (old + (-tol, -tol, tol, tol)).contains(q) or (old + (tol, tol, -tol, -tol)).contains(q):
                continue
            dist = {"left": abs(q.x - old.x0), "right": abs(q.x - old.x1),
                    "top": abs(q.y - old.y0), "bottom": abs(q.y - old.y1)}
            side = min(dist, key=dist.__getitem__)
            along = ((q.y - old.y0) / max(old.height, 0.01) if side in ("left", "right")
                     else (q.x - old.x0) / max(old.width, 0.01))
            if (anywhere or 0.2 <= along <= 0.8) and not any(abs(q - x) < 0.5 for x, _, _ in out):
                out.append((q, p, side))
    return out


def _clear_spot(box: pymupdf.Rect, old: pymupdf.Rect, pad: float, d: float,
                words: list[tuple[pymupdf.Rect, str]], paths: list[dict[str, Any]],
                hold: str | None = None) -> tuple[pymupdf.Rect, float]:
    """A box wider than the old symbol: slide it along its long side (never off the old symbol's
    place, so the wires still meet it) to where it covers the least text and other symbols.
    hold: the side its only wires come in on; it stays there when it slides along that line."""
    extra = (max(box.width, box.height) - d) / 2
    if extra < 0.3 and hold is None:
        return box, 0.0
    gone = old + (-0.5 - pad, -0.5 - pad, 0.5 + pad, 0.5 + pad)
    others = [r for r, _ in words if not gone.contains(r)]
    touch = old + (-1.5, -1.5, 1.5, 1.5)
    others += [p["rect"] + (-0.5, -0.5, 0.5, 0.5) for p in paths if not gone.contains(p["rect"])
               and max(p["rect"].width, p["rect"].height) < 6 * d
               and not any(touch.contains(q) for q in p["pts"])]       # wires into the old symbol are fine
    along_x = box.width >= box.height
    best: tuple[float, pymupdf.Rect] | None = None
    if hold is not None and (hold in ("left", "right")) == along_x:
        fs: tuple[float, ...] = (0.0,)     # sliding would pull it off the wire or back over it
    else:
        fs = (0.0, 1.0, -1.0, 0.5, -0.5, 1.5, -1.5)
    for f in fs:
        r = box + ((f * extra, 0, f * extra, 0) if along_x else (0, f * extra, 0, f * extra))
        score = sum(abs(r & o) for o in others if r.intersects(o)) + 0.001 * abs(f)
        if best is None or score < best[0]:
            best = (score, r)
    assert best is not None
    return best[1], best[0]


def _bridge_wires(ends: list[tuple[pymupdf.Point, dict[str, Any], str]], new: pymupdf.Rect, round_: bool,
                  color: tuple[float, float, float], width: float) -> list[dict[str, Any]]:
    """Wires that stopped on the old outline: draw the short piece up to the new outline."""
    nc = (new.tl + new.br) / 2
    step_in = {"left": pymupdf.Point(1, 0), "right": pymupdf.Point(-1, 0),
               "top": pymupdf.Point(0, 1), "bottom": pymupdf.Point(0, -1)}
    out: list[dict[str, Any]] = []
    for q, p, side in ends:
        col = _rgb(p["color"]) if p["color"] else color
        w = p["width"] or width
        sideways = side in ("left", "right")
        if round_:
            r = min(new.width, new.height) / 2
            off = (q.y - nc.y) if sideways else (q.x - nc.x)
            if abs(off) >= r:
                continue
            reach = (abs(q.x - nc.x) if sideways else abs(q.y - nc.y)) - math.sqrt(r * r - off * off)
        else:
            if not ((new.y0 - 0.6 <= q.y <= new.y1 + 0.6) if sideways else (new.x0 - 0.6 <= q.x <= new.x1 + 0.6)):
                # the wire would miss a thin fuse: jog over to the middle of the fuse's near side
                q2 = pymupdf.Point(q.x, nc.y) if sideways else pymupdf.Point(nc.x, q.y)
                out.append({"op": "line", "p1": tuple(q), "p2": tuple(q2), "color": col, "width": w})
                q = q2
            reach = {"left": new.x0 - q.x, "right": q.x - new.x1, "top": new.y0 - q.y, "bottom": q.y - new.y1}[side]
        if reach > 0.3:    # new outline is further in: extend the wire
            # start a little back on the old wire, so the join has no gap
            back = 0.0 if p.get("jogged") else 1.0
            line = {"op": "line", "p1": tuple(q - step_in[side] * back), "p2": tuple(q + step_in[side] * reach),
                    "color": col, "width": w}
            if "restore_from" in p:  # from a neighbour box: dropped if that box is erased too
                line["restore_from"] = p["restore_from"]
            out.append(line)
    return out


# ------------------------------------------------------------------ applying

def apply(doc_id: str, plan_id: str, ids: list[str], prompt: str,
          moves: dict[str, list[float]] | None = None) -> dict[str, Any]:
    with _lock:
        p = _plans.get(plan_id)
        if p is None:
            p = _plan_again(doc_id, plan_id)    # the backend restarted since the preview: made again
        if p is None or p["doc"] != doc_id:
            raise EditError("This preview has expired. Send the prompt again.")
        meta = _meta(doc_id)
        if p["version"] != meta["current"]:
            raise EditError("The drawing changed after this preview. Send the prompt again.")
        chosen = [c for c in p["changes"] if c.id in set(ids)]
        if not chosen:
            raise EditError("Tick at least one change to apply.")
        src = pdf_path(doc_id)
        new_n = max(v["n"] for v in meta["versions"]) + 1
        doc = pymupdf.open(src)
        try:
            # a cloud dragged in the preview: that change is made where the cloud was put
            chosen = [_moved(doc[c.page], c, (moves or {}).get(c.id)) for c in chosen]
            _apply_ops(doc, chosen)
            out = _dir(doc_id) / f"v{new_n}.pdf"
            doc.save(out, garbage=3, deflate=True)
        except Exception as exc:
            log.exception("PDF edit failed")
            raise EditError(f"The change could not be written into the PDF ({exc}).") from exc
        finally:
            doc.close()
        # a new edit after undo drops the redo versions
        cur = meta["current"]
        keep = [v for v in meta["versions"] if v["n"] <= cur]
        for v in meta["versions"]:
            if v["n"] > cur:
                (_dir(doc_id) / f"v{v['n']}.pdf").unlink(missing_ok=True)
        label = chosen[0].title if len(chosen) == 1 else f"{chosen[0].title} ({len(chosen)} places)"
        keep.append({"n": new_n, "label": label, "prompt": prompt[:300], "changes": len(chosen), "at": _now()})
        while len(keep) > MAX_VERSIONS:
            old = keep.pop(1)  # keep the upload, drop the oldest edit
            (_dir(doc_id) / f"v{old['n']}.pdf").unlink(missing_ok=True)
        meta["versions"] = keep
        meta["current"] = new_n
        _save_meta(doc_id, meta)
        _carry_ocr(doc_id, cur, new_n, chosen)
        _plans.pop(plan_id, None)
        _plan_file(doc_id, plan_id).unlink(missing_ok=True)
    return info(doc_id)


_POINT_KEYS = ("p1", "p2", "origin", "c")
_RECT_KEYS = ("rect", "restore_from")


def _moved(page: pymupdf.Page, c: Change, d: list[float] | None) -> Change:
    """The change made where its cloud was put in the preview: moved by d[0], d[1] (page fractions, as on
    screen) and sized by d[2] (1 = as planned) around its centre. What it draws moves and is sized with
    the cloud; what it erases stays. A remove clears exactly the area of the cloud as the user left it."""
    if not d or len(d) < 2:
        return c
    k = float(d[2]) if len(d) > 2 and d[2] else 1.0
    k = min(4.0, max(0.3, k))
    if abs(d[0]) < 1e-4 and abs(d[1]) < 1e-4 and abs(k - 1) < 1e-3:
        return c
    a, b = _from_view(page, [0, 0, 0, 0]), _from_view(page, [d[0], d[1], d[0], d[1]])
    vx, vy = b.x0 - a.x0, b.y0 - a.y0
    cx, cy = (c.box.x0 + c.box.x1) / 2, (c.box.y0 + c.box.y1) / 2
    draws = any(o["op"] in ("poly", "circle", "text") for o in c.ops)

    def pt(q: Any) -> tuple[float, float]:
        return (cx + (q[0] - cx) * k + vx, cy + (q[1] - cy) * k + vy)

    def shift(o: dict[str, Any]) -> dict[str, Any]:
        if o["op"] == "redact" and draws or o.get("fixed"):
            return o           # what is erased, and the drawing's own bits drawn again, stay where they were
        o = dict(o)
        for key in _POINT_KEYS:
            if key in o and o[key] is not None:
                o[key] = pt(o[key])
        for key in _RECT_KEYS:
            if key in o and o[key] is not None:
                r = o[key]
                o[key] = (*pt((r[0], r[1])), *pt((r[2], r[3])))
        if "pts" in o:
            o["pts"] = [pt(q) for q in o["pts"]]
        if "rings" in o:
            o["rings"] = [[pt(q) for q in ring] for ring in o["rings"]]
        if o["op"] == "circle" and "r" in o:
            o["r"] = o["r"] * k
        if o["op"] == "text" and "size" in o:
            o["size"] = o["size"] * k
        return o

    box = pymupdf.Rect(*pt((c.box.x0, c.box.y0)), *pt((c.box.x1, c.box.y1)))
    box.normalize()
    if not draws:
        # a remove whose cloud was moved or sized: exactly the cloud's area is cleared (lines that only
        # pass through it, like a wire, stay); a scan has no lines or text, so its pixels are whited out
        return Change(c.id, c.page, c.kind, c.title, c.detail, box, [_redact(box, True, not _has_text(page))])
    return Change(c.id, c.page, c.kind, c.title, c.detail, box, [shift(o) for o in c.ops])


def _apply_ops(doc: pymupdf.Document, changes: list[Change]) -> None:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for c in changes:
        by_page.setdefault(c.page, []).extend(c.ops)
    for pno, ops in by_page.items():
        page = doc[pno]
        red = [o for o in ops if o["op"] == "redact"]
        # 1) drawn lines only (wide box, text kept), 2) text / pixels / white fill (tight box)
        art = [o for o in red if o["graphics"]]
        # MuPDF keeps a line that one erase box covers when another erase box only touches it, so
        # overlapping erase boxes go in separate passes
        passes: list[list[pymupdf.Rect]] = []
        for o in art:
            p = o.get("pad", 0.0)
            r = pymupdf.Rect(o["rect"]) + (-p, -p, p, p)
            for group in passes:
                if not any(r.intersects(g) for g in group):
                    group.append(r)
                    break
            else:
                passes.append([r])
        for group in passes:
            for r in group:
                page.add_redact_annot(r, fill=False, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        if art:
            _white_out_leftovers(page, [pymupdf.Rect(o["rect"]) + (-o.get("pad", 0.0), -o.get("pad", 0.0),
                                                                   o.get("pad", 0.0), o.get("pad", 0.0)) for o in art])
        red = [o for o in red if not o.get("art_only")]   # outline-only erases keep nearby text
        if red:
            fill_any = any(o["fill"] for o in red)
            for o in red:
                page.add_redact_annot(pymupdf.Rect(o["rect"]), fill=WHITE if o["fill"] else False, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS if fill_any else pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        erased = [pymupdf.Rect(o["rect"]) + (-o.get("pad", 0.0), -o.get("pad", 0.0), o.get("pad", 0.0), o.get("pad", 0.0))
                  for o in art]
        for o in ops:
            if o["op"] == "line" and "restore_from" in o:
                own = pymupdf.Rect(o["restore_from"])
                if any(e.contains(pymupdf.Point(o["p1"])) and max(abs(a - b) for a, b in zip(e, own)) > 0.01
                       for e in erased):
                    continue  # the neighbour is being erased in this same edit
            if o["op"] == "line":
                page.draw_line(pymupdf.Point(o["p1"]), pymupdf.Point(o["p2"]), color=o["color"],
                               width=o["width"], lineCap=o.get("cap", 0), overlay=True)
        pdf_symbols.apply_ops(page, [o for o in ops if o["op"] in ("poly", "circle")])
        for o in ops:
            if o["op"] == "text":
                _insert_text(page, o)


def _white_out_leftovers(page: pymupdf.Page, rects: list[pymupdf.Rect]) -> None:
    """MuPDF cannot remove a line that is one piece of a longer path drawn elsewhere too (some CAD
    exports put all the lamp rays in one path). Paint any such piece left inside an erase box white."""
    left = [p for p in page.get_drawings()
            if any(e.contains(pymupdf.Rect(p["rect"]) + (-0.01, -0.01, 0.01, 0.01)) for e in rects)]
    if not left:
        return
    sh = page.new_shape()
    for p in left:
        for it in p["items"]:
            if it[0] == "l":
                sh.draw_line(it[1], it[2])
            elif it[0] == "c":
                sh.draw_bezier(it[1], it[2], it[3], it[4])
            elif it[0] == "re":
                sh.draw_rect(it[1])
            elif it[0] == "qu":
                sh.draw_quad(it[1])
        sh.finish(color=WHITE, fill=WHITE if p.get("fill") is not None else None,
                  width=(p.get("width") or 0.5) + 0.8, closePath=False, lineCap=1)
    sh.commit(overlay=True)


def _insert_text(page: pymupdf.Page, o: dict[str, Any]) -> None:
    origin = pymupdf.Point(o["origin"])
    sq = float(o.get("squeeze", 1.0))
    morph = None
    if sq < 0.999:
        horizontal = o["rotate"] in (0, 180)
        morph = (origin, pymupdf.Matrix(sq, 0, 0, 1, 0, 0) if horizontal else pymupdf.Matrix(1, 0, 0, sq, 0, 0))
    page.insert_text(origin, o["text"], fontsize=o["size"], fontname=FONT, color=o["color"],
                     rotate=o["rotate"], morph=morph, overlay=True)


def symbols_help() -> list[dict[str, Any]]:
    return [{"key": k, "name": v[0], "tokens": v[1]} for k, v in SYMBOLS.items()]


__all__ = ["EditError", "open_file", "info", "plan", "apply", "goto", "step", "pdf_path", "symbols_help", "symbol"]
