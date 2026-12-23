"""Components the user adds from the app (Add component), without touching the code.

    trace(image bytes)          -> outline of the symbol in the photo (OpenCV, no AI)
    save(fields, image)         -> config/user_components.yaml + config/symbols/<key>.json / .png
    remove(cid)                 -> takes it out again
    listing()                   -> what the user added

Every change is checked by loading the whole registry with it first (registry._load); a change
that would break it is refused and nothing is written. The old user file is kept in
config/backups/ before each change, then the registry is reloaded (no restart).
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

import registry

BACKUP_DIR = registry.CONFIG_FILE.parent / "backups"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_POINTS = 3000            # all outlines together; more detail is simplified away
WORK_SIDE = 400              # the cropped symbol is traced at this size (longer side, pixels)
BREAKER_RATING = [r'\d+(?:\.\d+)?A[FT]?/?,?', r'\d+(?:\.\d+)?kA', r'\(?\d+mA\)?', 'TPN|TP|SPN|SP|DP|[1-4]P,?',
                  r'\d+A,\s*\d+P']
PLAIN_RATING = [r'\d+(?:\.\d+)?k?A', 'TPN|TP|SPN|SP|DP|[1-4]P,?']
CATEGORIES = ("accessory", "meter", "relay", "switch")

_lock = threading.Lock()


class UserComponentError(ValueError):
    """Shown to the user as is."""


# ------------------------------------------------------------------ photo -> outline

def trace(data: bytes) -> dict[str, Any]:
    """Outline of the drawing in a photo / scan / screenshot of one symbol.

    Dark lines on a light background (or the other way round). Returns filled outlines with their
    nesting depth (0 = ink, 1 = hole in it, 2 = ink inside a hole ...), centred on 0, longer side 1,
    y up, and the width / height ratio."""
    if not data:
        raise UserComponentError("The picture is empty.")
    if len(data) > MAX_IMAGE_BYTES:
        raise UserComponentError("The picture is too big (8 MB at most). Crop it to the symbol.")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise UserComponentError("This file is not a picture that can be read. Use PNG or JPG.")
    if img.ndim == 3 and img.shape[2] == 4:            # transparent PNG: put it on white
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        img = (img[:, :, :3].astype(np.float32) * alpha + 255.0 * (1 - alpha)).astype(np.uint8)
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    big = max(gray.shape)
    if big > 1600:
        gray = cv2.resize(gray, None, fx=1600 / big, fy=1600 / big, interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if ink.mean() > 127:                                # light lines on a dark background
        ink = 255 - ink
    # drop specks (dust, jpeg noise)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
    keep = max(6, int(0.0004 * ink.size))
    clean = np.zeros_like(ink)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= keep:
            clean[labels == i] = 255
    ys, xs = np.nonzero(clean)
    if len(xs) == 0:
        raise UserComponentError("No drawing was found in the picture. Use dark lines on a white background.")
    if clean.mean() > 0.6 * 255:
        raise UserComponentError("The picture is mostly dark. Crop it to the symbol, on a white background.")
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    crop = clean[y0:y1 + 1, x0:x1 + 1]
    scale = WORK_SIDE / max(crop.shape)
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    crop = cv2.copyMakeBorder((crop > 127).astype(np.uint8) * 255, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=0)
    contours, hier = cv2.findContours(crop, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if not contours or hier is None:
        raise UserComponentError("No drawing was found in the picture.")
    hier = hier[0]

    def depth(i: int) -> int:
        d = 0
        while hier[i][3] >= 0:
            i = hier[i][3]
            d += 1
        return d

    h_px, w_px = crop.shape[0] - 4, crop.shape[1] - 4
    side = max(h_px, w_px)
    eps = 0.003 * side
    for _ in range(6):
        polys: list[tuple[int, np.ndarray]] = []
        for i, c in enumerate(contours):
            if cv2.contourArea(c) < 4:
                continue
            a = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
            if len(a) >= 3:
                polys.append((depth(i), a))
        if sum(len(a) for _, a in polys) <= MAX_POINTS:
            break
        eps *= 1.8
    polys.sort(key=lambda t: t[0])                      # ink first, then holes, then ink inside holes
    cx, cy = 2 + w_px / 2, 2 + h_px / 2
    paths = [[[round((float(x) - cx) / side, 4), round(-(float(y) - cy) / side, 4)] for x, y in a] for _, a in polys]
    return {"paths": paths, "depth": [d for d, _ in polys], "aspect": round(w_px / h_px, 4) if h_px else 1.0}


# ------------------------------------------------------------------ the user file

def _read() -> dict[str, Any]:
    if not registry.USER_FILE.exists():
        return {"components": {}}
    raw = yaml.safe_load(registry.USER_FILE.read_text(encoding="utf-8")) or {}
    raw.setdefault("components", {})
    raw["components"] = raw["components"] or {}
    return raw


HEADER = ("# Components added from the app (Add component). Written by the app: edit them there.\n"
          "# Same fields as components.yaml, plus placement (breaker | on_line | beside_line) and bom_items.\n"
          "# Symbols: config/symbols/<key>.json (outline) and <key>.png (the uploaded picture).\n")


def _dump(data: dict[str, Any]) -> str:
    return HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)


def _check_and_write(data: dict[str, Any]) -> None:
    """Load the registry with this user file; only if that works, back up the old one and write it."""
    text = _dump(data)
    tmp = registry.USER_FILE.with_suffix(".yaml.new")
    tmp.write_text(text, encoding="utf-8")
    try:
        registry._load(registry.CONFIG_FILE, tmp)
    except registry.RegistryError as e:
        tmp.unlink(missing_ok=True)
        msg = str(e).split(":\n", 1)[-1].strip()
        raise UserComponentError(_friendly(msg)) from None
    if registry.USER_FILE.exists():
        BACKUP_DIR.mkdir(exist_ok=True)
        shutil.copy2(registry.USER_FILE, BACKUP_DIR / f"user_components-{time.strftime('%Y%m%d-%H%M%S')}.yaml")
    tmp.replace(registry.USER_FILE)
    registry.reload()


def _friendly(msg: str) -> str:
    """Registry messages in plain words for the form."""
    reg = registry.get()
    out = []
    for line in msg.splitlines():
        m = re.search(r"word '(.+?)' is listed under both (\w+) and (\w+)", line)
        if m:
            owner = reg.get(m.group(2))
            out.append(f"The word \"{m.group(1)}\" already means {owner.name if owner else m.group(2)}. "
                       f"Use another word for this component.")
            continue
        out.append(line.strip())
    return " ".join(out)


# ------------------------------------------------------------------ public

def _id_of(name: str) -> str:
    cid = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:30]
    if not cid or not cid[0].isalpha():
        cid = "U_" + cid
    return cid


def _words(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,\n]", str(raw or ""))
    out: list[str] = []
    for w in items:
        w = re.sub(r"\s+", " ", str(w)).strip().upper()
        if w and w not in out:
            out.append(w[:60])
    return out


def listing() -> list[dict[str, Any]]:
    data = _read()
    out = []
    for cid, c in data["components"].items():
        key = (c.get("symbol") or {}).get("key", "")
        out.append({"id": cid, "name": c.get("name", cid), "label": c.get("label", ""),
                    "description": c.get("description", ""), "rating": c.get("rating", ""),
                    "words": c.get("words", []), "category": c.get("category", ""),
                    "placement": c.get("placement", ""), "rating_style": c.get("rating_style", "amp"),
                    "bom_items": c.get("bom_items", []), "symbol": registry.get().custom_symbol(key) if key else None})
    return out


def save(fields: dict[str, Any], image: bytes | None, cid: str | None = None) -> dict[str, Any]:
    """Add a component, or change the one with id cid (a new picture is optional then)."""
    name = re.sub(r"\s+", " ", str(fields.get("name") or "")).strip()[:80]
    if not name:
        raise UserComponentError("Give the component a name.")
    words = _words(fields.get("words"))
    label = re.sub(r"\s+", " ", str(fields.get("label") or "")).strip().upper()[:40] or (words[0] if words else "")
    if label and label not in words:
        words.insert(0, label)
    if name.upper()[:60] not in words:      # the name is a word people write for it too
        words.append(name.upper()[:60])
    if not words:
        raise UserComponentError("Give at least one word or label people write for it (like SDF).")
    placement = fields.get("placement")
    if placement not in registry.PLACEMENTS:
        raise UserComponentError("Choose where it is drawn: in place of the breaker, on the feeder line, "
                                 "or beside the feeder line.")
    category = "breaker" if placement == "breaker" else str(fields.get("category") or "accessory")
    if placement != "breaker" and category not in CATEGORIES:
        raise UserComponentError(f"Category must be one of: {', '.join(CATEGORIES)}.")
    rating_style = fields.get("rating_style") or "amp"
    if rating_style not in ("amp", "af_at"):
        raise UserComponentError("Rating style must be amp (63A) or af_at (250AF/ 200AT).")
    description = re.sub(r"\s+", " ", str(fields.get("description") or "")).strip()[:120]
    rating = re.sub(r"\s+", " ", str(fields.get("rating") or "")).strip().upper()[:30]
    if rating and not re.fullmatch(r"[\w./,\- ]+", rating):
        raise UserComponentError("Rating may only have letters, numbers and . / , - (like 63A or 30mA).")
    if placement == "breaker":
        rating = ""      # a breaker's rating comes from each feeder / the Incoming
    # its BOM line: name, then rating (or the rating of the line it sits on) and description
    spec = ", ".join(x for x in (rating or "to suit {rating_a}A", description) if x)
    bom_items = [] if placement == "breaker" else [{"item": name, "spec": spec, "qty": 1, "unit": "No"}]

    with _lock:
        data = _read()
        comps: dict[str, Any] = data["components"]
        if cid is not None and cid not in comps:
            raise UserComponentError("That component is not in your list any more.")
        new_id = cid or _id_of(fields.get("id") or label or name)
        if cid is not None and not _words(fields.get("words")):      # keep the words saved before
            words = [w for w in [label, *(comps[cid].get("words") or []), name.upper()[:60]] if w]
            words = list(dict.fromkeys(words))
        if cid is None and (new_id in comps or registry.get().get(new_id)):
            raise UserComponentError(f"A component with id {new_id} is already there. Use another name or label.")
        key = (comps.get(cid or "", {}).get("symbol") or {}).get("key") or new_id.lower()
        sym_json = registry.SYMBOL_DIR / f"{key}.json"
        sym_png = registry.SYMBOL_DIR / f"{key}.png"
        if image is None and not sym_json.exists():
            raise UserComponentError("Upload a picture of the symbol.")
        outline = trace(image) if image is not None else None

        tokens = [w for w in words if " " not in w][:4] or [label]
        entry: dict[str, Any] = {"name": name, "category": category, "words": words, "label": label}
        if description:
            entry["description"] = description
        if rating:
            entry["rating"] = rating
        if placement == "breaker":
            entry |= {"shape": "custom", "rating_style": rating_style}
        entry |= {"placement": placement,
                  "symbol": {"key": key, "tokens": tokens, "shape": "custom", "label": label,
                             "rating": BREAKER_RATING if placement == "breaker" else PLAIN_RATING}}
        if bom_items:
            entry["bom_items"] = bom_items
        comps[new_id] = entry

        # symbol files first (the registry check needs the outline file); put the old ones back on failure
        registry.SYMBOL_DIR.mkdir(parents=True, exist_ok=True)
        old = {p: p.read_bytes() for p in (sym_json, sym_png) if p.exists()} if outline else {}
        if outline is not None:
            sym_json.write_text(json.dumps(outline, separators=(",", ":")), encoding="utf-8")
            sym_png.write_bytes(image or b"")
        try:
            _check_and_write(data)
        except Exception:
            if outline is not None:
                for p in (sym_json, sym_png):
                    if p in old:
                        p.write_bytes(old[p])
                    else:
                        p.unlink(missing_ok=True)
            raise
    return {"id": new_id, **entry}


def remove(cid: str) -> None:
    with _lock:
        data = _read()
        c = data["components"].pop(cid, None)
        if c is None:
            raise UserComponentError("That component is not in your list.")
        _check_and_write(data)
        key = (c.get("symbol") or {}).get("key")
        if key:
            BACKUP_DIR.mkdir(exist_ok=True)
            for ext in ("json", "png"):
                p = registry.SYMBOL_DIR / f"{key}.{ext}"
                if p.exists():
                    p.replace(BACKUP_DIR / f"{key}-{time.strftime('%Y%m%d-%H%M%S')}.{ext}")
