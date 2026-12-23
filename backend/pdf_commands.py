"""Turn a plain-English edit prompt into one edit command, by rules (no AI, no key).

Examples it understands:
    replace ammeter with voltmeter        change 630A to 800A
    remove the ammeter on page 2          delete "SPARE"
    add a voltmeter next to the ammeter   add text "FUTURE" (with a point or area selected)
    erase the selected area

If the rules cannot read the prompt, app.py may ask the AI (llm.pdf_command) when a key is set.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

import registry

# ------------------------------------------------------------------ symbols


class _Symbols(Mapping[str, tuple[str, list[str], list[str]]]):
    """key -> (display name, tokens written inside the symbol, words people use for it).
    Read live from config/components.yaml (every component that has a `symbol:`)."""

    def _data(self) -> dict[str, tuple[str, list[str], list[str]]]:
        return registry.get().symbols()

    def __getitem__(self, key: str) -> tuple[str, list[str], list[str]]:
        return self._data()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data())

    def __len__(self) -> int:
        return len(self._data())


SYMBOLS = _Symbols()


def _aliases() -> list[tuple[str, str]]:
    """(word, symbol key), longest first so "ammeter selector switch" wins over "ammeter"."""
    return sorted(((alias, key) for key, (_, _, aliases) in SYMBOLS.items() for alias in aliases),
                  key=lambda x: -len(x[0]))

_FILLER = re.compile(
    r"\b(the|a|an|all|every|each|this|that|these|those|selected|existing|old|new|one|ones|symbol|symbols|"
    r"label|labels|text|word|words|value|values|please|kindly|from|in|of|drawing|sld|pdf|here|there|it)\b",
    re.I)
_PAGE = re.compile(r"\b(?:on|in|at)?\s*(?:page|pg|sheet|p\.)\s*(\d+)\b", re.I)
_QUOTED = re.compile(r"[\"“”'‘’`]([^\"“”'‘’`]+)[\"“”'‘’`]")


class CommandError(ValueError):
    """The prompt could not be turned into an edit; message is user-facing."""


@dataclass
class Target:
    kind: str                # "symbol" | "text"
    text: str                # symbol key, or the literal text
    label: str = ""          # what to show the user
    tokens: list[str] = field(default_factory=list)
    rating: str = ""         # "2A" in "2A fuse": written beside the new symbol
    word: str = ""           # the word the user wrote for the symbol ("mccb")
    of: str = ""             # text target that is the label of a symbol ("MCCB" -> mccb)
    only: list[str] = field(default_factory=list)   # the names written ("DTL", "IDMTL"): only these labels

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Command:
    action: str                       # remove | replace | add | add_text | erase_area
    target: Target | None = None      # what to find
    new: Target | None = None         # what it becomes / what to add
    page: int | None = None           # 1-based page filter
    side: str = "auto"                # add: right | left | above | below | auto
    in_selection: bool = False        # the user pointed at a selected area

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["target"] = self.target.to_dict() if self.target else None
        d["new"] = self.new.to_dict() if self.new else None
        return d


def symbol(key: str) -> Target:
    name, tokens, _ = SYMBOLS[key]
    return Target("symbol", key, name, list(tokens))


def findable(t: Target) -> bool:
    """Can this symbol be found on a drawing? By the text in / next to it, or (lamps) by its shape."""
    return t.kind != "symbol" or bool(t.tokens) or registry.get().symbol_shape(t.text) in ("lamp", "lamps")


def as_target(t: Target | None) -> Target | None:
    """What to look for on the drawing. A symbol that cannot be found by itself (a breaker is drawn
    as a plain bump; only its label says MCCB) is looked for as its name, like before."""
    if t is None or findable(t):
        return t
    info = registry.get().symbol_info(t.text)
    # the name written on drawings ("ISOL", "MCCB"), not the word typed ("isolator", "moulded case")
    w = (info.label if info is not None and info.label else (t.word or t.text)).upper()
    return Target("text", w, f"“{w}”", of=t.text)


def symbol_list() -> list[dict[str, Any]]:
    return [{"key": k, "name": v[0], "tokens": v[1]} for k, v in SYMBOLS.items()]


_NUM = r"\d+(?:\.\d+)?"
_RATING = re.compile(
    rf"(?<![\w.])(?:0\s*-\s*{_NUM}\s*k?[av]"                       # meter range 0-1500A, 0-500V
    rf"|{_NUM}\s*af\s*/\s*{_NUM}\s*at"                              # 100AF/ 100AT
    rf"|{_NUM}\s*(?:amps?|a[ft]?|ka|ma|kv|v|kva|va|kw))(?![a-z0-9])"  # 63A, 30mA, 15VA
    r"(?:\s*,?\s*(?:tpn|tp|spn|sp|dp|[1-4]p)(?![a-z0-9]))?",         # poles: 63A TPN
    re.I)


def rating_of(text: str) -> str:
    """The rating the user wrote for a new symbol ("add 63a tpn mccb" -> "63A TPN"), or ""."""
    m = _RATING.search(text)
    if not m:
        return ""
    r = re.sub(r"(?i)amps?", "A", m.group(0))
    r = re.sub(r"\s*-\s*", "-", r)
    r = re.sub(r"\s*/\s*", "/ ", r)
    r = re.sub(r"\s*,\s*", ", ", r)
    r = re.sub(r"(?<=\d)\s+(?=[a-zA-Z])", "", r)                 # "63 A" -> "63A"
    units = {"a": "A", "af": "AF", "at": "AT", "ka": "kA", "ma": "mA", "kv": "kV", "v": "V", "kva": "kVA",
             "va": "VA", "kw": "kW", "p": "P"}
    r = re.sub(r"(?<=\d)([a-zA-Z]+)", lambda x: units.get(x.group(1).lower(), x.group(1)), r)
    r = re.sub(r"(?i)\b(tpn|tp|spn|sp|dp)\b", lambda x: x.group(1).upper(), r)
    return re.sub(r"\s+", " ", r).strip()


def to_target(raw: str, quoted: bool = False) -> Target | None:
    """'the ammeter' -> symbol target, '"630A"' / 630A -> text target."""
    s = raw.strip().strip(".,;:!?").strip()
    if not s:
        return None
    if not quoted:
        # "A meter" / "V-meter": capital letter + meter (lower-case "a meter" is just an article)
        m = re.fullmatch(r"(?:the\s+)?([AV])[\s-]?meters?", s, flags=0)
        if m:
            return symbol("ammeter" if m.group(1) == "A" else "voltmeter")
        low = " " + re.sub(r"\s+", " ", s.lower()) + " "
        for alias, key in _aliases():
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}s?(?![a-z0-9])", low):
                # 'ct' alone is a symbol; '630a ct ratio' is text
                if len(alias) <= 3 and len(_FILLER.sub(" ", s).split()) > 1:
                    continue
                t = symbol(key)
                t.word = alias
                # a symbol with several names (IDMTL / DTL): the ones the user wrote, so only those are found
                t.only = [a.upper() for a, k in _aliases() if k == key and
                          re.search(rf"(?<![a-z0-9]){re.escape(a)}s?(?![a-z0-9])", low)]
                t.rating = rating_of(s)
                if t.rating:
                    t.label = f"{t.rating} {t.label.lower()}"
                return t
        s = _FILLER.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip().strip(".,;:!?")
        if not s:
            return None
    return Target("text", s, f"“{s}”")


# ------------------------------------------------------------------ parsing

_REPLACE = [
    # replace X with Y / swap X for Y / change X to Y / convert X into Y / X -> Y
    re.compile(r"^(?:please\s+)?(?:replace|swap|substitute|exchange)\s+(?P<old>.+?)\s+(?:with|by|for|to|into)\s+(?P<new>.+)$", re.I),
    re.compile(r"^(?:please\s+)?(?:change|convert|turn|rename|update|make|edit|modify|correct)\s+(?P<old>.+?)\s+(?:to|into|as|with|=)\s+(?P<new>.+)$", re.I),
    re.compile(r"^(?:please\s+)?(?:use|put|place|fit|install)\s+(?P<new>.+?)\s+(?:instead\s+of|in\s+place\s+of|in\s+the\s+place\s+of|in\s+place\s+of\s+the)\s+(?P<old>.+)$", re.I),
    re.compile(r"^(?P<old>.+?)\s*(?:->|→|=>)\s*(?P<new>.+)$", re.I),
]
_REMOVE = re.compile(r"^(?:please\s+)?(?:remove|delete|erase|clear|hide|drop|take\s+out|get\s+rid\s+of|cut|wipe)\s+(?P<what>.*)$", re.I)
_ADD = re.compile(
    r"^(?:please\s+)?(?:add|insert|place|put|draw|include)\s+(?P<new>.+?)"
    r"(?:\s+(?P<side>next\s+to|beside|near|alongside|right\s+of|to\s+the\s+right\s+of|left\s+of|to\s+the\s+left\s+of|"
    r"above|over|below|under|beneath|after|before|with)\s+(?P<ref>.+))?$", re.I)
_WRITE = re.compile(r"^(?:please\s+)?(?:write|type|add\s+text|add\s+a\s+note|add\s+note|add\s+label|label)\s*(?P<text>.*)$", re.I)

_SIDE = {"right": "right", "after": "right", "left": "left", "before": "left", "above": "above", "over": "above",
         "below": "below", "under": "below", "beneath": "below"}


def _side(word: str | None) -> str:
    if not word:
        return "auto"
    for k, v in _SIDE.items():
        if k in word.lower():
            return v
    return "auto"


def _take(raw: str, quotes: list[str]) -> Target | None:
    """Target from a phrase; a quoted part wins and is taken literally."""
    m = _QUOTED.search(raw)
    if m:
        return Target("text", m.group(1).strip(), f"“{m.group(1).strip()}”")
    for q in quotes:
        if q in raw:
            return Target("text", q, f"“{q}”")
    return to_target(raw)


def parse(prompt: str, has_selection: bool = False) -> Command:
    text = re.sub(r"\s+", " ", prompt.strip())
    if not text:
        raise CommandError("Type what to change, for example: Replace ammeter with voltmeter.")
    page = None
    pm = _PAGE.search(text)
    if pm:
        page = int(pm.group(1))
        text = (text[:pm.start()] + text[pm.end():]).strip()
    quotes = [q.strip() for q in _QUOTED.findall(text)]
    low = text.lower()
    in_sel = has_selection  # a selected area always limits the search

    # erase the selected area
    if re.match(r"^(?:please\s+)?(?:erase|clear|remove|delete|blank|white\s*out|wipe)\s*"
                r"(?:the\s+)?(?:selected|selection|this|marked|highlighted)?\s*(?:area|region|box|part|portion|everything|all|selection)?\s*$", low):
        if not has_selection:
            raise CommandError("Select an area on the drawing first (Select area tool), then ask to erase it.")
        return Command("erase_area", page=page, in_selection=True)

    # write text
    m = _WRITE.match(text)
    if m and not re.match(r"^(?:add|insert|place|put)\s+(?!text|a note|note|label)", low):
        t = _QUOTED.search(m.group("text"))
        words = t.group(1) if t else m.group("text").strip()
        words = re.sub(r"^(?:text|note|label)\s*[:\-]?\s*", "", words, flags=re.I).strip()
        words = re.sub(r"\s+(?:here|at the selected (?:point|area)|in the selected area)$", "", words, flags=re.I)
        if not words:
            raise CommandError("Say which text to add, for example: Add text \"SPARE\".")
        if not has_selection:
            raise CommandError("Click the Select area tool and mark where the text should go, then send again.")
        return Command("add_text", new=Target("text", words, f"“{words}”"), page=page, in_selection=True)

    for rx in _REPLACE:
        m = rx.match(text)
        if m:
            old, new = as_target(_take(m.group("old"), quotes)), _take(m.group("new"), quotes[1:] if len(quotes) > 1 else [])
            if old and new:
                if old.kind == "symbol" and new.kind == "text" and len(new.text) > 12:
                    raise CommandError(f"“{new.text}” is too long to write inside the {old.label.lower()}.")
                return Command("replace", target=old, new=new, page=page, in_selection=in_sel)

    m = _REMOVE.match(text)
    if m:
        what = m.group("what").strip()
        tgt = as_target(_take(what, quotes)) if what else None
        if tgt is None:
            if has_selection:
                return Command("erase_area", page=page, in_selection=True)
            raise CommandError("Say what to remove, for example: Remove the ammeter.")
        return Command("remove", target=tgt, page=page, in_selection=in_sel)

    m = _ADD.match(text)
    if m:
        new = _take(m.group("new"), quotes[:1])
        ref = as_target(_take(m.group("ref"), quotes[1:])) if m.group("ref") else None
        if new is None:
            raise CommandError("Say what to add, for example: Add a voltmeter next to the ammeter.")
        if new.kind == "text" and ref is None:
            if not has_selection:
                raise CommandError("Click the Select area tool and mark where it should go, then send again.")
            return Command("add_text", new=new, page=page, in_selection=True)
        if ref is None:
            if has_selection:
                return Command("add", new=new, page=page, in_selection=True)
            raise CommandError(f"Say where to add the {new.label.lower()}, for example: next to the ammeter, "
                               "or select a spot on the drawing first.")
        return Command("add", target=ref, new=new, page=page, side=_side(m.group("side")), in_selection=in_sel)

    raise CommandError("I could not read that. Try: Replace ammeter with voltmeter, Remove \"SPARE\", "
                       "Change 630A to 800A, or Add a voltmeter next to the ammeter.")


def from_dict(d: dict[str, Any]) -> Command:
    """Command JSON (from the AI) -> Command, with targets checked against the known symbols."""
    def tgt(x: Any) -> Target | None:
        if not isinstance(x, dict) or not str(x.get("text") or "").strip():
            return None
        t = str(x["text"]).strip()
        if x.get("kind") == "symbol" and t in SYMBOLS:
            return symbol(t)
        return Target("text", t, f"“{t}”")
    action = str(d.get("action") or "")
    if action not in ("remove", "replace", "add", "add_text", "erase_area"):
        raise CommandError("I could not read that edit. Try a shorter prompt like: Replace ammeter with voltmeter.")
    page = d.get("page")
    return Command(action, as_target(tgt(d.get("target"))), tgt(d.get("new")),
                   int(page) if isinstance(page, (int, float)) and page > 0 else None,
                   str(d.get("side") or "auto") if d.get("side") in _SIDE.values() else "auto")
