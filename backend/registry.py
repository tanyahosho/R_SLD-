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
# Components the user added from the app (Add component): same format, plus placement / bom_items,
# kept apart so components.yaml (hand-written, with comments) is never rewritten by code.
USER_FILE = Path(__file__).parent / "config" / "user_components.yaml"
SYMBOL_DIR = Path(__file__).parent / "config" / "symbols"   # <key>.json: drawn outline of a custom symbol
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
                   "dot", "plugin", "motorized", "custom"] = "circle"   # how Edit PDF draws it (pdf_symbols.py);
    #                                                      custom = outline saved in config/symbols/<key>.json
    name: str | None = None                             # Edit PDF name, if not the component's name
    lid: bool = False                                   # box: meter lid line across the top
    letters: list[str] = Field(default_factory=list)    # split: the two letters; lamps: L1 L2 L3
    label: str | None = None                            # name written beside the symbol (default: token)
    rating: list[str] = Field(default_factory=list)     # regexes: words of its rating text (63AF/ TPN 0-1500A)
    aliases: list[str] = Field(default_factory=list)    # extra Edit PDF prompt words ("relay"), not for drawings
    prefix: str | None = None                           # written just before it ("D" of a digital ELR); found by it


class BomItem(BaseModel):
    """A BOM line a user component adds wherever it is used ({rating_a} is the feeder rating)."""
    model_config = ConfigDict(extra="forbid")
    item: str
    spec: str = ""
    qty: int = Field(default=1, ge=1)
    unit: str = "No"


PLACEMENTS = ("breaker", "on_line", "beside_line")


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
    shape: Literal["acb", "bump", "rcd", "isolator", "fuse_switch", "custom"] | None = None
    label: str | None = None
    rating_style: Literal["amp", "af_at", "rcd"] = "amp"
    pole_style: Literal["tpn", "4p"] = "tpn"
    bom: list[Literal["handle", "din_rail", "fuse_link"]] = Field(default_factory=list)
    symbol: Symbol | None = None
    # user components only (config/user_components.yaml)
    placement: Literal["breaker", "on_line", "beside_line"] | None = None   # where an outgoing feeder draws it
    bom_items: list[BomItem] = Field(default_factory=list)
    description: str = ""                               # written by the user; goes into its BOM line
    rating: str = ""                                    # fixed rating ("63A"), written before its label
    user: bool = False                                  # set when loaded from user_components.yaml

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


class UserFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    components: dict[str, Component] = Field(default_factory=dict)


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
        # user components drawn on / beside a feeder line are feeder extras of their own (name = id)
        self.user_extras = [c.id for c in self.components.values()
                            if c.user and c.placement in ("on_line", "beside_line")]
        self._custom: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _regexes(c: Component, drawing: bool) -> list[str]:
        skip = {s.upper() for s in c.skip_in_drawings} if drawing else set()
        return [word_regex(w) for w in c.words if w.upper() not in skip] + \
               [p for p in c.patterns if p.upper() not in skip]

    # ---- lookups
    def spans(self, cid: str, text: str) -> list[tuple[int, int]]:
        """Where this component's words / patterns are in the text: (start, end) of each match."""
        rx = self._rx.get((cid, False))
        return [m.span() for m in rx.finditer(text)] if rx else []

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
        """Feeder extras named in an edit prompt, in options.yaml order, then user components."""
        return [n for n, rx in self._extra_rx.items() if rx and rx.search(text)] + \
               [u for u in self.user_extras if self.matches(u, text)]

    def has_feeder_extra(self, text: str, name: str) -> bool:
        if name in self.user_extras:
            return self.matches(name, text)
        rx = self._extra_rx.get(name)
        return bool(rx and rx.search(text))

    def user_extras_in(self, text: str, drawing: bool = False) -> list[str]:
        """User components (feeder extras) named in a text."""
        return [u for u in self.user_extras if self.matches(u, text, drawing)]

    def feeder_extras_for_kinds(self, kinds: set[str]) -> list[str]:
        return [n for n, fx in self._feeder_extras.items() if kinds & set(fx.kinds)]

    def drawing_tag(self, text: str, tag: str) -> bool:
        if tag in self.user_extras:
            return self.matches(tag, text, True)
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

    def custom_symbol(self, key: str) -> dict[str, Any]:
        """Outline of a custom symbol: {"paths": [[[x, y], ...], ...], "depth": [...], "aspect": w / h}.
        Points are centred on 0, the longer side is 1 long, y points up. Empty paths if the file is gone."""
        if key not in self._custom:
            try:
                self._custom[key] = json.loads((SYMBOL_DIR / f"{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                log.warning("custom symbol %s could not be read: %s", key, e)
                self._custom[key] = {"paths": [], "depth": [], "aspect": 1.0}
        return self._custom[key]


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise RegistryError(f"{path.name} is missing ({path}).") from e
    except yaml.YAMLError as e:
        raise RegistryError(f"{path.name} is not valid YAML: {e}") from e


def _model(model: type[BaseModel], raw: Any, name: str) -> Any:
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        lines = [f"  {'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()]
        raise RegistryError(f"{name} has mistakes:\n" + "\n".join(lines)) from e


def user_problems(cid: str, c: Component, builtin: dict[str, Component]) -> list[str]:
    """Rules only user components have (the shared ones are checked in _load)."""
    out: list[str] = []
    if cid in builtin:
        out.append(f"{cid}: this id is already a built-in component, choose another")
    if c.placement is None:
        out.append(f"{cid}: choose where it is drawn (placement: {', '.join(PLACEMENTS)})")
    if c.placement == "breaker" and (c.category != "breaker" or c.shape != "custom"):
        out.append(f"{cid}: in place of the breaker means category breaker and shape custom")
    if c.placement in ("on_line", "beside_line") and (c.category == "breaker" or c.shape):
        out.append(f"{cid}: a component on / beside the feeder line is not a breaker")
    if c.kind:
        out.append(f"{cid}: user components have no kind")
    if not c.symbol or c.symbol.shape != "custom":
        out.append(f"{cid}: needs its own symbol (symbol.shape custom)")
    elif not (SYMBOL_DIR / f"{c.symbol.key}.json").exists():
        out.append(f"{cid}: symbol file config/symbols/{c.symbol.key}.json is missing")
    return out


def _load(path: Path, user_path: Path | None = None) -> Registry:
    data: RegistryFile = _model(RegistryFile, _read_yaml(path), path.name)
    problems: list[str] = []
    if user_path is not None and user_path.exists():
        raw = _read_yaml(user_path) or {}
        user: UserFile = _model(UserFile, raw, user_path.name)
        for cid, c in user.components.items():
            # its name is always a word people write for it (ZCT finds the ZCT, whatever its label)
            nm = re.sub(r"\s+", " ", c.name or "").strip().upper()
            if nm and nm not in {w.upper() for w in c.words}:
                c.words.append(nm[:60])
            problems += user_problems(cid, c, data.components)
            c.user = True
            data.components.setdefault(cid, c)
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
        if not c.user and (c.placement or c.bom_items or c.description or c.rating or c.shape == "custom"):
            problems.append(f"{cid}: placement / bom_items / custom shape are for user components "
                            f"(config/user_components.yaml)")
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
        names = path.name + (f" / {user_path.name}" if user_path is not None and user_path.exists() else "")
        raise RegistryError(f"{names} has mistakes:\n" + "\n".join(f"  {p}" for p in problems))
    return Registry(data)


_current: Registry | None = None
_load_lock = threading.Lock()


def get() -> Registry:
    """The loaded registry (read from components.yaml on first use)."""
    global _current
    if _current is None:
        with _load_lock:
            if _current is None:
                _current = _load(CONFIG_FILE, USER_FILE)
    return _current


def reload() -> Registry:
    """Read components.yaml again. If the file is wrong, RegistryError is raised and the old one stays."""
    global _current
    new = _load(CONFIG_FILE, USER_FILE)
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
             "shape": c.shape, "symbol": c.symbol.key if c.symbol else None, "user": c.user,
             "placement": c.placement} for c in get().components.values()]


def builtin_zct() -> bool:
    """Is the built-in ZCT in components.yaml (not commented out)? When it is off, the ELR group draws
    and lists no ZCT of its own, so a ZCT the user adds from the app is the only one the app knows."""
    return any(c.kind == "zct" and not c.user for c in get().components.values())


def user_breakers() -> list[str]:
    """User components drawn in the breaker slot (feeder types the user added)."""
    return [c.id for c in get().components.values() if c.user and c.placement == "breaker"]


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
