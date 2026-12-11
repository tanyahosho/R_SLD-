"""Component registry: loads config/components.yaml once, checks it, and answers
"which component does this text name?" for every reader in the app.

    import registry
    registry.breaker_type("250AF/200AT TPN MCCB")          -> "MCCB"
    registry.has_kind("WITH CORE BALANCE CT", "zct")       -> True
    registry.find("63A TPN XYZ")                           -> []   (unknown: report it, never guess)

Contexts: drawing=True leaves out the words a component lists under skip_in_drawings
(used by pdf_reader / OCR); drawing=False is for prompts, Excel BOMs and edit prompts.

CLI (from backend/):
    python registry.py validate          check components.yaml
    python registry.py check "<text>"    show what a label is read as
    python registry.py unrecognized      last labels nothing matched
"""
from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

CONFIG_FILE = Path(__file__).parent / "config" / "components.yaml"
LOG_DIR = Path(__file__).parent / "logs"
UNRECOGNIZED_LOG = LOG_DIR / "unrecognized.jsonl"
MAX_LOG_BYTES = 2 * 1024 * 1024

KINDS = ("zct", "elr", "ct", "spd", "meter", "ammeter", "voltmeter", "selector", "relay", "lamp", "ats")

log = logging.getLogger("reverse_sld")


class RegistryError(ValueError):
    """components.yaml is wrong. The message says where and how to fix it."""


# ------------------------------------------------------------------ yaml model

class Symbol(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    tokens: list[str] = Field(default_factory=list)     # text inside / next to the symbol that finds it
    shape: Literal["circle", "box", "fuse", "lamp", "lamps", "selector", "split", "coil", "zct", "spd", "bump",
                   "acb", "isolator", "meters", "ats", "interlock", "contactor", "tapoff", "photocell", "cartridge",
                   "dot", "plugin", "motorized"] = "circle"   # how Edit PDF draws it (see pdf_symbols.py)
    name: str | None = None                             # Edit PDF name, if not the component's name
    lid: bool = False                                   # box: meter lid line across the top
    letters: list[str] = Field(default_factory=list)    # split: the two letters; lamps: L1 L2 L3
    label: str | None = None                            # name written beside the symbol (default: token)
    rating: list[str] = Field(default_factory=list)     # regexes: words of its rating text (63AF/ TPN 0-1500A)
    aliases: list[str] = Field(default_factory=list)    # extra Edit PDF prompt words ("relay"), not for drawings
    prefix: str | None = None                           # written just before it ("D" of a digital ELR); found by it


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = ""
    name: str
    category: Literal["breaker", "meter", "relay", "accessory", "switch"]
    kind: str | None = None
    words: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)
    skip_in_drawings: list[str] = Field(default_factory=list)
    skip_in_edit_pdf: list[str] = Field(default_factory=list)
    # breakers / switching devices drawn in the breaker slot
    shape: Literal["acb", "bump", "rcd", "isolator", "fuse_switch"] | None = None
    label: str | None = None
    rating_style: Literal["amp", "af_at", "rcd"] = "amp"
    pole_style: Literal["tpn", "4p"] = "tpn"
    bom: list[Literal["handle", "din_rail", "fuse_link"]] = Field(default_factory=list)
    symbol: Symbol | None = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str | None) -> str | None:
        if v is not None and v not in KINDS:
            raise ValueError(f"kind '{v}' is not known. Use one of: {', '.join(KINDS)}")
        return v

    @property
    def is_breaker(self) -> bool:
        return self.shape is not None


class FeederExtra(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kinds: list[str]
    words: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)


class RegistryFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    components: dict[str, Component]
    feeder_extras: dict[str, FeederExtra]
    drawing_tags: dict[str, list[str]]


# ------------------------------------------------------------------ matching helpers

def word_regex(word: str) -> str:
    """'AIR CIRCUIT BREAKER' -> whole-word regex, any spacing, optional plural S."""
    parts = [re.escape(p) for p in word.strip().split()]
    body = r"\s+".join(parts) + "(?:S)?"
    start = r"\b" if re.match(r"\w", word.strip()) else ""
    end = r"\b" if re.search(r"\w$", word.strip()) else ""
    return start + body + end


def _compile(regexes: list[str]) -> re.Pattern[str] | None:
    if not regexes:
        return None
    return re.compile("|".join(f"(?:{r})" for r in regexes), re.I)


class Registry:
    def __init__(self, data: RegistryFile) -> None:
        self.components: dict[str, Component] = data.components
        self.feeder_extra_names = list(data.feeder_extras)
        self._feeder_extras = data.feeder_extras
        self._drawing_tags = data.drawing_tags
        self._symbols: dict[str, tuple[str, list[str], list[str]]] | None = None
        self._rx: dict[tuple[str, bool], re.Pattern[str] | None] = {}
        for cid, c in self.components.items():
            for drawing in (False, True):
                self._rx[(cid, drawing)] = _compile(self._regexes(c, drawing))
        self.breakers = [c for c in self.components.values() if c.is_breaker]
        self._kind_rx: dict[tuple[str, bool], re.Pattern[str] | None] = {}
        for k in KINDS:
            for drawing in (False, True):
                rxs = [r for c in self.components.values() if c.kind == k for r in self._regexes(c, drawing)]
                self._kind_rx[(k, drawing)] = _compile(rxs)
        self._extra_rx = {
            name: _compile([r for k in fx.kinds for c in self.components.values() if c.kind == k
                            for r in self._regexes(c, False)] + [word_regex(w) for w in fx.words] + fx.patterns)
            for name, fx in self._feeder_extras.items()}
        self._tag_rx = {
            name: _compile([r for k in kinds for c in self.components.values() if c.kind == k
                            for r in self._regexes(c, True)])
            for name, kinds in self._drawing_tags.items()}

    @staticmethod
    def _regexes(c: Component, drawing: bool) -> list[str]:
        skip = {s.upper() for s in c.skip_in_drawings} if drawing else set()
        return [word_regex(w) for w in c.words if w.upper() not in skip] + \
               [p for p in c.patterns if p.upper() not in skip]

    # ---- lookups
    def matches(self, cid: str, text: str, drawing: bool = False) -> bool:
        rx = self._rx.get((cid, drawing))
        return bool(rx and rx.search(text))

    def breaker_type(self, text: str, drawing: bool = False) -> str:
        """First breaker (file order) named in the text, or ''."""
        return next((c.id for c in self.breakers if self.matches(c.id, text, drawing)), "")

    def kind_rx(self, kind: str, drawing: bool = False) -> re.Pattern[str] | None:
        return self._kind_rx[(kind, drawing)]

    def has_kind(self, text: str, kind: str, drawing: bool = False) -> bool:
        rx = self._kind_rx[(kind, drawing)]
        return bool(rx and rx.search(text))

    def feeder_extras_in(self, text: str) -> list[str]:
        """Feeder extras named in an edit prompt, in options.yaml order."""
        return [n for n, rx in self._extra_rx.items() if rx and rx.search(text)]

    def has_feeder_extra(self, text: str, name: str) -> bool:
        rx = self._extra_rx.get(name)
        return bool(rx and rx.search(text))

    def feeder_extras_for_kinds(self, kinds: set[str]) -> list[str]:
        return [n for n, fx in self._feeder_extras.items() if kinds & set(fx.kinds)]

    def drawing_tag(self, text: str, tag: str) -> bool:
        rx = self._tag_rx.get(tag)
        return bool(rx and rx.search(text))

    def find(self, text: str, drawing: bool = False) -> list[str]:
        return [cid for cid in self.components if self.matches(cid, text, drawing)]

    def get(self, cid: str) -> Component | None:
        return self.components.get(cid)

    def symbols(self) -> dict[str, tuple[str, list[str], list[str]]]:
        """Edit PDF symbols: key -> (name, tokens inside the symbol, words people use for it)."""
        if self._symbols is None:
            self._symbols = {}
            for c in self.components.values():
                if c.symbol:
                    skip = {s.upper() for s in c.skip_in_edit_pdf}
                    self._symbols[c.symbol.key] = (c.symbol.name or c.name, list(c.symbol.tokens),
                                                   [w.lower() for w in c.words if w.upper() not in skip]
                                                   + [w.lower() for w in c.symbol.aliases])
        return self._symbols

    def symbol_shape(self, key: str) -> str:
        """Edit PDF: the shape a symbol is drawn with (pdf_symbols.SHAPES)."""
        s = self.symbol_info(key)
        return s.shape if s else "circle"

    def symbol_info(self, key: str) -> Symbol | None:
        for c in self.components.values():
            if c.symbol and c.symbol.key == key:
                return c.symbol
        return None


def _load(path: Path) -> Registry:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise RegistryError(f"{path.name} is missing ({path}).") from e
    except yaml.YAMLError as e:
        raise RegistryError(f"{path.name} is not valid YAML: {e}") from e
    try:
        data = RegistryFile.model_validate(raw)
    except ValidationError as e:
        lines = [f"  {'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()]
        raise RegistryError(f"{path.name} has mistakes:\n" + "\n".join(lines)) from e
    problems: list[str] = []
    owner: dict[str, str] = {}
    sym_keys: dict[str, str] = {}
    for cid, c in data.components.items():
        c.id = cid
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", cid):
            problems.append(f"{cid}: ids are upper case letters, digits and _ (like FUSE_SWITCH)")
        if not c.words and not c.patterns:
            problems.append(f"{cid}: give at least one word or pattern")
        if c.category == "breaker" and not c.is_breaker:
            problems.append(f"{cid}: a breaker needs a shape (acb, bump, rcd, isolator, fuse_switch)")
        if c.kind and c.is_breaker:
            problems.append(f"{cid}: a breaker has a shape, not a kind")
        for p in c.patterns:
            try:
                re.compile(p)
            except re.error as e:
                problems.append(f"{cid}: pattern {p!r} is not a valid regular expression ({e})")
        known = {x.upper() for x in c.words + c.patterns}
        for s in c.skip_in_drawings:
            if s.upper() not in known:
                problems.append(f"{cid}: skip_in_drawings {s!r} is not one of its words or patterns")
        for s in c.skip_in_edit_pdf:
            if s.upper() not in {w.upper() for w in c.words}:
                problems.append(f"{cid}: skip_in_edit_pdf {s!r} is not one of its words")
            if not c.symbol:
                problems.append(f"{cid}: skip_in_edit_pdf is only for components with a symbol")
        for w in c.words:
            k = re.sub(r"\s+", " ", w.strip().upper())
            if k in owner and owner[k] != cid:
                problems.append(f"word {w!r} is listed under both {owner[k]} and {cid}: keep it in one")
            owner[k] = cid
        if c.symbol:
            for p in c.symbol.rating:
                try:
                    re.compile(p)
                except re.error as e:
                    problems.append(f"{cid}: symbol rating {p!r} is not a valid regular expression ({e})")
            if c.symbol.key in sym_keys:
                problems.append(f"{cid}: symbol key '{c.symbol.key}' is also used by {sym_keys[c.symbol.key]}")
            sym_keys[c.symbol.key] = cid
    for name, fx in data.feeder_extras.items():
        for k in fx.kinds:
            if k not in KINDS:
                problems.append(f"feeder_extras.{name}: kind '{k}' is not known")
    for name, kinds in data.drawing_tags.items():
        for k in kinds:
            if k not in KINDS:
                problems.append(f"drawing_tags.{name}: kind '{k}' is not known")
    if problems:
        raise RegistryError(f"{path.name} has mistakes:\n" + "\n".join(f"  {p}" for p in problems))
    return Registry(data)


_current: Registry | None = None
_load_lock = threading.Lock()


def get() -> Registry:
    """The loaded registry (read from components.yaml on first use)."""
    global _current
    if _current is None:
        with _load_lock:
            if _current is None:
                _current = _load(CONFIG_FILE)
    return _current


def reload() -> Registry:
    """Read components.yaml again. If the file is wrong, RegistryError is raised and the old one stays."""
    global _current
    new = _load(CONFIG_FILE)
    with _load_lock:
        _current = new
    return new


# ------------------------------------------------------------------ module-level shortcuts

def breaker_type(text: str, drawing: bool = False) -> str:
    return get().breaker_type(text, drawing)


def has_kind(text: str, kind: str, drawing: bool = False) -> bool:
    return get().has_kind(text, kind, drawing)


def kind_rx(kind: str, drawing: bool = False) -> re.Pattern[str] | None:
    return get().kind_rx(kind, drawing)


def find(text: str, drawing: bool = False) -> list[str]:
    return get().find(text, drawing)


def breaker(btype: str) -> Component | None:
    """Registry entry of a breaker type. A type the user typed (open enum, like ELCB or
    SWITCH_DISCONNECTOR) is matched by its words; None when nothing matches."""
    reg = get()
    c = reg.get(btype)
    if c and c.is_breaker:
        return c
    found = reg.breaker_type(str(btype).replace("_", " "))
    return reg.get(found) if found else None


def shape(btype: str) -> str:
    c = breaker(btype)
    return c.shape if c and c.shape else "bump"


def drawing_label(btype: str) -> str:
    """Name written on the drawing: the registry label of a listed type, else the type as typed."""
    c = get().get(btype)
    if c and c.is_breaker:
        return c.label or btype.replace("_", " ")
    return btype.replace("_", " ")


def rating_style(btype: str) -> str:
    c = breaker(btype)
    return c.rating_style if c else "amp"


def pole_style(btype: str) -> str:
    c = breaker(btype)
    return c.pole_style if c else "tpn"


def bom_flag(btype: str, flag: str) -> bool:
    c = breaker(btype)
    return bool(c and flag in c.bom)


# ------------------------------------------------------------------ unknown labels

_log_lock = threading.Lock()


def log_unrecognized(source: str, text: str) -> None:
    """Keep a label nothing matched, so it can be added to components.yaml later. Never raises."""
    try:
        text = re.sub(r"\s+", " ", str(text)).strip()[:200]
        if not text:
            return
        with _log_lock:
            LOG_DIR.mkdir(exist_ok=True)
            if UNRECOGNIZED_LOG.exists() and UNRECOGNIZED_LOG.stat().st_size > MAX_LOG_BYTES:
                UNRECOGNIZED_LOG.replace(UNRECOGNIZED_LOG.with_suffix(".jsonl.1"))
            with open(UNRECOGNIZED_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source,
                                     "text": text}, ensure_ascii=False) + "\n")
    except Exception as e:  # logging must never break a drawing
        log.warning("could not log an unrecognized label: %s", e)


def unrecognized(limit: int = 200) -> list[dict[str, Any]]:
    """Latest unrecognized labels, newest first, each text once with how often it was seen."""
    if not UNRECOGNIZED_LOG.exists():
        return []
    seen: dict[str, dict[str, Any]] = {}
    for line in UNRECOGNIZED_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        key = row.get("text", "").upper()
        cur = seen.pop(key, {"count": 0})
        seen[key] = {**row, "count": cur["count"] + 1}
    return list(reversed(list(seen.values())))[:limit]


def summary() -> list[dict[str, Any]]:
    """Components for the API / UI."""
    return [{"id": c.id, "name": c.name, "category": c.category, "kind": c.kind, "words": c.words,
             "shape": c.shape, "symbol": c.symbol.key if c.symbol else None} for c in get().components.values()]


# ------------------------------------------------------------------ CLI

def _main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "validate"
    try:
        reg = get()
    except RegistryError as e:
        print(e)
        return 1
    if cmd == "validate":
        from schema import enum_values
        n_b = len(reg.breakers)
        print(f"components.yaml OK: {len(reg.components)} components ({n_b} breakers), "
              f"{len(reg.symbols())} Edit PDF symbols.")
        for key in ("feeder_types", "incomer_breakers", "bus_coupler_breakers"):
            missing = [v for v in enum_values(key) if not breaker(v)]
            if missing:
                print(f"  note: options.yaml {key} has {', '.join(missing)} with no entry in components.yaml "
                      f"(drawn as a plain breaker)")
        return 0
    if cmd == "check":
        text = " ".join(argv[2:]).upper()
        for drawing in (False, True):
            ids = reg.find(text, drawing)
            where = "drawing (PDF / OCR)" if drawing else "prompt / Excel / edit"
            print(f"{where}: {', '.join(ids) if ids else 'nothing matched (unrecognized)'}")
            if ids:
                print(f"  breaker type: {reg.breaker_type(text, drawing) or '-'}")
        return 0
    if cmd == "unrecognized":
        for row in unrecognized(50):
            print(f"{row['count']:>4} x  [{row.get('source')}]  {row['text']}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
