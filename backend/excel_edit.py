"""A chat edit on a drawing made from an Excel BOM is made in the Excel rows, not in the drawing, so the
rows stay the one source: the panel is then read again from them (text_sld.from_rows). Rules only, no AI.

    add 2 nos 63A TPN MCCB for AC        -> a new row after the last feeder row
    add ZCT to the incoming              -> a new row in the Incoming's rows
    remove F3 / remove F3-F5             -> its row loses one from its quantity (or goes, with its CT rows)
    remove ZCT from the incoming         -> the Incoming's ZCT row goes
    remove all spare feeders
    change F2 to 200A / make F4 spare    -> F2 gets a row of its own (split off its group), then changed
    add ELR to F1 / remove ELR from F1
    change the incoming to 1600A ACB     -> the Incoming breaker row
    busbar 3200A / aluminium busbar      -> the busbar row
    change all 100A MCCB to 125A
    page A0                              -> the page size (not a row)

Rows keep a mark: 'new' (added here or in the table), 'changed', or '' (as uploaded), to highlight them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import registry
from text_edit import REF_RE, _refs
from text_sld import (QTY_RE, TextSldError, add_question, _find_columns, _pole_txt, _qty, _to_qty, classify, row_kind)

VERB_ADD = re.compile(r"^\s*(?:PLEASE\s+)?(?:ADD|INSERT|INCLUDE|PUT)\b")
VERB_REMOVE = re.compile(r"^\s*(?:PLEASE\s+)?(?:REMOVE|DELETE|DROP|TAKE\s+OUT)\b")
INCOMING_RE = re.compile(r"\bINCOM\w*|\bMAIN\s+BREAKER|\bI\s*/\s*C\b")
AFAT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*AF\s*/\s*\d+(?:\.\d+)?\s*AT\b", re.I)
AMP_RE = re.compile(r"\b\d+(?:\.\d+)?\s*A(?:MPS?)?\b(?!\s*/)", re.I)
POLE_RE = re.compile(r"\b(?:TPN|TP|SPN|SP|DPN|DP|[1-4]\s*P(?:OLES?)?)\b", re.I)
TYPE_RE = re.compile(r"\b(?:MCCB|MCB|RCCB|RCBO|ACB|ISOLATOR|SFU|FSU)\b", re.I)

# a feeder extra -> the accessory row written for it, and the row kinds that are it
EXTRA_ROW = {"ELR": "ELR (earth leakage relay)", "METERING": "Digital Meter (DM) with CT", "PROTECTION": "IDMTL Protection Relay",
             "LAMPS": "Indication Lamps L1 L2 L3"}
EXTRA_KINDS = {"ELR": {"elr", "zct"}, "METERING": {"meter", "ammeter"}, "PROTECTION": {"relay"}, "LAMPS": {"lamp"}}


# a quantity cell: a number, then at most a short unit ("2 Nos", "1 Set", "3 Pcs", "12"): group 1 is the unit
QTY_CELL_RE = re.compile(r"^\s*\d+(?:\.0+)?\s*([A-Za-z]{1,5}\.?)?\s*$")


@dataclass
class Row:
    cells: list[str]
    mark: str = ""
    keys: list[str] = field(default_factory=list)   # the parts of the drawing it made (F2, S1:BRK, BUS ...)


@dataclass
class Sheet:
    header: list[str]
    rows: list[Row]
    desc: int
    qty: int | None
    done: list[str] = field(default_factory=list)
    page: str = ""

    # ---- cells
    def text(self, r: Row) -> str:
        return r.cells[self.desc] if self.desc < len(r.cells) else ""

    def set_text(self, r: Row, s: str) -> None:
        self._cell(r, self.desc, s)

    def n(self, r: Row) -> int:
        if self.qty is None:
            q, _ = _qty(self.text(r).upper())
            return q or 1
        return _to_qty(r.cells[self.qty] if self.qty < len(r.cells) else "") or 1

    def set_n(self, r: Row, n: int) -> None:
        if self.qty is None:
            return
        self._cell(r, self.qty, self.fmt_qty(n, r.cells[self.qty] if self.qty < len(r.cells) else ""))

    def fmt_qty(self, n: int, like: str = "") -> str:
        """The quantity written like the sheet writes it: "2 Nos", "1 No", or a plain 2."""
        # only a real quantity ("2 Nos", "1 Set", 4) is a sample: a heading in the Qty column ("GENERAL ITEMS")
        # once made a new row read "14 GENERAL ITEMS"
        def is_qty(v: str) -> bool:
            return bool(QTY_CELL_RE.match(v))
        if not is_qty(like):
            like = ""
        sample = like or next((r.cells[self.qty] for r in self.rows if self.qty is not None and self.qty < len(r.cells)
                               and is_qty(r.cells[self.qty])), "")
        if re.search(r"[A-Za-z]", sample):
            unit = QTY_CELL_RE.match(sample).group(1)  # type: ignore[union-attr]
            if re.fullmatch(r"(?i)nos?\.?", unit):
                unit = "No" if n == 1 else "Nos"
            return f"{n} {unit}"
        return str(n)

    def _cell(self, r: Row, i: int, v: str) -> None:
        while len(r.cells) <= i:
            r.cells.append("")
        if r.cells[i] != v:
            r.cells[i] = v
            r.mark = r.mark or "changed"

    def new_row(self, n: int, desc: str) -> Row:
        r = Row([""] * max(len(self.header), self.desc + 1, (self.qty or 0) + 1), "new")
        r.cells[self.desc] = desc
        if self.qty is not None:
            r.cells[self.qty] = self.fmt_qty(n)
        return r

    # ---- rows of a part of the drawing
    def kind(self, r: Row) -> str:
        """What the row is, read like the Excel reader reads it ("control": a 2A fuse row, not a feeder)."""
        return row_kind(self.text(r))

    def owner(self, key: str) -> Row | None:
        """The breaker / motor row that made this part (F3, M1, S1:BRK)."""
        return next((r for r in self.rows if key in r.keys and self.kind(r) in ("breaker", "motor")), None)

    def group(self, owner: Row) -> list[Row]:
        """The owner row and the accessory rows listed under it for the same parts (its CTs, ELR ...)."""
        i = self.rows.index(owner)
        out = [owner]
        for r in self.rows[i + 1:]:
            if self.kind(r) in ("breaker", "motor") or not r.keys or not set(r.keys) <= set(owner.keys):
                break
            out.append(r)
        return out

    def insert_after(self, anchor: list[Row], rows: list[Row]) -> None:
        i = self.rows.index(anchor[-1]) + 1 if anchor else len(self.rows)
        if i > 0:
            self._fill_from(self.rows[i - 1], rows)
        self.rows[i:i] = rows

    def _col(self, rx: str) -> int:
        return next((j for j, h in enumerate(self.header) if re.search(rx, str(h or ""), re.I)), -1)

    def _fill_from(self, above: Row, rows: list[Row]) -> None:
        """New rows take the Board / Section of the row above, and the next Sr No (later Sr Nos move up by one)."""
        for j in (self._col(r"\b(board|panel|db|section|location|feeder\s*group)\b"),
                  self._col(r"\bsection\b")):
            if j < 0 or j in (self.desc, self.qty):
                continue
            v = above.cells[j] if j < len(above.cells) else ""
            for r in rows:
                if v and not (r.cells[j] if j < len(r.cells) else "").strip():
                    while len(r.cells) <= j:
                        r.cells.append("")
                    r.cells[j] = v
        sr = self._col(r"^\s*(s\.?\s*no|sr\.?\s*no|sl\.?\s*no|serial|sno)\b")
        if sr < 0 or sr in (self.desc, self.qty):
            return
        top = 0
        for r in self.rows[:self.rows.index(above) + 1]:
            c = (r.cells[sr] if sr < len(r.cells) else "").strip()
            if c.isdigit():
                top = int(c)
        if not top:
            return
        k = 0
        for r in rows:
            if not (r.cells[sr] if sr < len(r.cells) else "").strip():
                k += 1
                while len(r.cells) <= sr:
                    r.cells.append("")
                r.cells[sr] = str(top + k)
        if k:
            for r in self.rows[self.rows.index(above) + 1:]:
                c = (r.cells[sr] if sr < len(r.cells) else "").strip()
                if c.isdigit():
                    r.cells[sr] = str(int(c) + k)   # renumbering only: not marked as changed

    def remove_rows(self, rows: list[Row]) -> None:
        gone = {id(r) for r in rows}
        self.rows = [r for r in self.rows if id(r) not in gone]

    # ---- one feeder on its own
    def split(self, key: str) -> list[Row] | None:
        """The rows of just this one feeder: a row for 2 feeders gives one of them a copy of its own."""
        own = self.owner(key)
        if own is None:
            return None
        grp = self.group(own)
        n = self.n(own)
        if n <= 1 or len(own.keys) <= 1:
            return grp
        copies = []
        for r in grp:
            q = self.n(r)
            # a row may be for only some of the ways (lamps on 2 of 3): its share is per way it is for
            m = n if r is own else len(r.keys)
            if key not in r.keys:
                continue
            each = q // m if q % m == 0 else (1 if r is own else 0)
            if each == 0:
                continue
            c = Row(list(r.cells), "new", [key])
            self.set_n(c, each)
            c.mark = "new"
            copies.append(c)
            if r is own or q % m == 0:
                self.set_n(r, q - each)
            r.keys = [k for k in r.keys if k != key]
        self.insert_after(grp, copies)
        return copies

    def drop(self, key: str) -> bool:
        """Take one feeder out: one less in its row (and its CT rows), or the rows go."""
        own = self.owner(key)
        if own is None:
            return False
        grp = self.group(own)
        n = self.n(own)
        if n <= 1 or len(own.keys) <= 1:
            self.remove_rows(grp)
            return True
        empty = []
        for r in grp:
            q = self.n(r)
            if r is own:
                self.set_n(r, q - 1)
            elif key in r.keys and q % len(r.keys) == 0:
                # its share of this way (a row for only some of the ways: lamps on 2 of 3)
                left = q - q // len(r.keys)
                if left:
                    self.set_n(r, left)
                else:
                    empty.append(r)
            r.keys = [k for k in r.keys if k != key]
        self.remove_rows(empty)
        return True


def _rerate(desc: str, af: int, at: int, btype: str = "", poles: int = 0) -> str:
    """The same description with another rating (type / poles)."""
    if af:
        rating = f"{af}AF / {at or af}AT" if (AFAT_RE.search(desc) or btype in ("MCCB", "ACB")) else f"{af}A"
        if AFAT_RE.search(desc):
            desc = AFAT_RE.sub(rating, desc, count=1)
        elif AMP_RE.search(desc):
            desc = AMP_RE.sub(rating, desc, count=1)
        else:
            desc = f"{rating} {desc}"
    if btype and btype != "ACB" or btype == "ACB" and TYPE_RE.search(desc):
        if TYPE_RE.search(desc):
            desc = TYPE_RE.sub(btype.replace("_", " "), desc, count=1)
    if poles:
        pt = _pole_txt(poles, btype or "MCCB")
        desc = POLE_RE.sub(pt, desc, count=1) if POLE_RE.search(desc) else desc
    return desc


def _rating(text: str) -> tuple[int, int]:
    """A rating written on its own ('to 400A', '250AF/200AT'): classify() reads one only with a breaker type."""
    m = re.search(r"(\d{1,4})\s*AF\s*/\s*(\d{1,4})\s*AT", text, re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d{1,4})\s*A(?:MPS?)?\b", text, re.I)
    return (int(m.group(1)), int(m.group(1))) if m else (0, 0)


def _strip_qty(text: str) -> tuple[int, str]:
    """'2 nos 63A TPN MCCB for AC' -> (2, '63A TPN MCCB for AC'), case kept."""
    up = text.upper()
    for rx in QTY_RE:
        m = rx.search(up)
        if m and 0 < int(m.group(1)) <= 200:
            return int(m.group(1)), re.sub(r"\s+", " ", (text[:m.start()] + " " + text[m.end():])).strip(" ,.-")
    n, _ = _qty(up)
    if n:
        words = text.split(None, 1)
        return n, (words[1] if len(words) > 1 else "").strip(" ,.-")
    return 1, text.strip(" ,.-")


def _body(message: str, verb: re.Pattern[str]) -> str:
    """The message without its verb and without 'to / from the incoming'."""
    t = re.sub(r"^\s*(?:please\s+)?(?:add|insert|include|put|remove|delete|drop|take\s+out)\s+(?:one\s+more|another|more)?",
               " ", message, flags=re.I)
    t = re.sub(r"\b(?:to|from|on|in)\s+(?:the\s+)?(?:incom\w*|main\s+breaker|i\s*/\s*c)\b.*$", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ,.")


def _way_keys(keys: list[str]) -> list[str]:
    """Row links may name a part of an outgoing way (F2:BRK, F2.DM|F2:METERING): the edits work on whole ways (F2)."""
    out: list[str] = []
    for k in keys:
        k = k.split("|")[-1]                       # "F3.DM|F3:METERING": the symbol, then its group
        k = re.split(r"[:.]", k)[0] if re.fullmatch(r"[FM]\d+[:.].+", k) else k
        if k not in out:
            out.append(k)
    return out


def edit_rows(header: list[str], rows: list[list[str]], marks: list[str], links: dict[str, list[str]],
              message: str) -> tuple[list[list[str]], list[str], str, str]:
    """Apply one chat edit to the rows. Returns (rows, marks, reply, page). Raises TextSldError."""
    col = _find_columns([header, *rows] if header else rows)
    sheet = Sheet(header, [Row(list(r), (marks[i] if i < len(marks) else "") or "", _way_keys(links.get(str(i), [])))
                           for i, r in enumerate(rows)], col.desc, col.qty)
    t = " " + re.sub(r"\s+", " ", message.upper()) + " "
    refs = _refs(t)
    add, rem = VERB_ADD.search(t), VERB_REMOVE.search(t)
    reg = registry.get()

    # ---- page: not a row
    pg = re.search(r"\b(A[0-4])\b", t)
    if pg and re.search(r"PAGE|SHEET|SIZE|PAPER|PRINT", t) and not refs:
        sheet.page = pg.group(1)
        sheet.done.append(f"page set to {pg.group(1)}")

    extras = reg.feeder_extras_in(t)
    incoming = INCOMING_RE.search(t)

    # ---- extras on given feeders: "add ELR to F1, F2" / "remove ELR from F1"
    if refs and extras and (add or rem):
        for key in refs:
            mine = sheet.split(key)
            if mine is None:
                continue
            if add:
                sheet.insert_after(mine, [sheet.new_row(1, EXTRA_ROW.get(x) or (reg.get(x).name if reg.get(x) else x))
                                          for x in extras])
            else:
                kinds = set().union(*(EXTRA_KINDS.get(x, set()) for x in extras))
                users = set(extras) - set(EXTRA_KINDS)
                sheet.remove_rows([r for r in mine[1:] if sheet.kind(r) in kinds or reg.user_extras_in(sheet.text(r)) and
                                   set(reg.user_extras_in(sheet.text(r))) & users])
        names = ", ".join(EXTRA_ROW.get(x, reg.get(x).name if reg.get(x) else x) for x in extras)
        sheet.done.append(f"{'added' if add else 'removed'} {names} {'on' if add else 'from'} {', '.join(refs)}")

    # ---- remove feeders / motors
    elif rem and (refs or "SPARE" in t) and not incoming:
        keys = refs or [k for r in sheet.rows if sheet.kind(r) in ("breaker", "motor") and "SPARE" in sheet.text(r).upper()
                        for k in r.keys]
        gone = [k for k in keys if sheet.drop(k)]
        missing = [k for k in refs if k not in gone]
        if not gone:
            raise TextSldError(f"{', '.join(refs) or 'No spare feeder'} is not in these rows.")
        sheet.done.append(f"removed {', '.join(gone)}" + (f" ({', '.join(missing)} not found)" if missing else ""))

    # ---- Incoming accessories: "add ZCT to the incoming" / "remove DM from incoming"
    elif incoming and (add or rem):
        body = _body(message, VERB_ADD if add else VERB_REMOVE)
        inc_rows = [r for r in sheet.rows if any(k.startswith("S") and ":" in k for k in r.keys)]
        if add:
            n, desc = _strip_qty(body)
            if not desc:
                raise TextSldError("Say what to add to the Incoming, for example: add ZCT to the incoming.")
            last = [inc_rows[-1]] if inc_rows else []
            sheet.insert_after(last, [sheet.new_row(n, desc)])
            sheet.done.append(f"added {desc} to the Incoming")
        else:
            want = classify(body.upper(), 1)
            users = set(reg.user_extras_in(body.upper()))
            hit = [r for r in inc_rows if sheet.kind(r) not in ("breaker", "motor") and
                   ((want.kind not in ("unknown", "note") and sheet.kind(r) == want.kind) or
                    users & set(reg.user_extras_in(sheet.text(r).upper())))]
            if not hit:
                raise TextSldError(f"No '{body}' row was found under the Incoming.")
            sheet.remove_rows(hit)
            sheet.done.append(f"removed {body} from the Incoming")

    # ---- add feeders / motors
    elif add and not refs:
        body = _body(message, VERB_ADD)
        it = classify(body.upper())
        if (q := add_question(body, it)) is not None:
            raise TextSldError(q)
        if it.kind in ("ammeter", "voltmeter", "selector", "meter", "spd", "lamp", "relay", "zct", "elr"):
            # an accessory on its own (add ammeter): a row under the Incoming
            n, desc = _strip_qty(body)
            inc_rows = [r for r in sheet.rows if any(k.startswith("S") and ":" in k for k in r.keys)]
            sheet.insert_after(inc_rows[-1:], [sheet.new_row(n, desc)])
            sheet.done.append(f"added {desc} to the Incoming")
        elif it.kind not in ("breaker", "motor"):
            raise TextSldError("What do you want to add? For example: add ammeter, add 2 nos 63A TPN MCCB.")
        else:
            n, desc = _strip_qty(body)
            fdr = [r for r in sheet.rows if any(re.fullmatch(r"[FM]\d+", k) for k in r.keys)]
            anchor = sheet.group(sheet.owner(fdr[-1].keys[-1]) or fdr[-1]) if fdr else \
                [r for r in sheet.rows if any(":" in k for k in r.keys)][-1:]
            # the last feeder's rows may go on past its breaker's group (a control fuse listed after it):
            # the new row goes after the very last feeder row, never in the middle of the feeder's rows
            if fdr and sheet.rows.index(fdr[-1]) > sheet.rows.index(anchor[-1]):
                anchor = [fdr[-1]]
            sheet.insert_after(anchor, [sheet.new_row(n, desc)])
            sheet.done.append(f"added {n} × {desc}")

    # ---- change given feeders: "change F2 to 200A" / "make F4 spare" / "F3 load Lift 1"
    elif refs:
        body = REF_RE.sub(" ", t)
        body = re.sub(r"\b(?:CHANGE|SET|MAKE|UPDATE|MODIFY|TO|AS|=|THE|FEEDERS?|INTO)\b", " ", body)
        it = classify(body)
        if not it.af:
            it.af, it.at = _rating(body)
        name = re.search(r"(?:LOAD|NAME|RENAME\s+\S+\s+TO|CALL\w*)\s*(?:NAME)?\s*[:=]?\s*(.+)$", message, re.I)
        changed = []
        for key in refs:
            mine = sheet.split(key)
            if mine is None:
                continue
            own = mine[0]
            d = sheet.text(own)
            if key.startswith("F") and (it.af or it.btype or it.poles):
                d = _rerate(d, it.af, min(it.at or it.af, it.af), it.btype, it.poles)
            if "SPARE" in t and "SPARE" not in d.upper():
                d = re.sub(r"\s+for\s+.+$", "", d, flags=re.I) + " - Spare"
            elif name:
                load = re.sub(r"^\s*(?:TO|AS)\s+", "", name.group(1).strip(), flags=re.I)[:40]
                d = (re.sub(r"\s+for\s+.+$", "", d, flags=re.I) + f" for {load}")
            sheet.set_text(own, d)
            changed.append(key)
        if not changed:
            raise TextSldError(f"{', '.join(refs)} is not in these rows. Feeders are F1, F2 ... and motors M1, M2 ...")
        sheet.done.append(f"changed {', '.join(changed)}")

    # ---- the Incoming breaker: "change the incoming to 1600A ACB"
    elif incoming:
        it = classify(re.sub(r"\b(?:CHANGE|SET|MAKE|UPDATE|THE|INCOM\w*|TO|AS|=)\b", " ", t))
        if not it.af:
            it.af, it.at = _rating(t)
        own = next((r for r in sheet.rows if any(k.endswith(":BRK") for k in r.keys)), None)
        if own is None or not (it.af or it.btype or it.poles):
            raise TextSldError("Say the new Incoming rating, for example: change the incoming to 1600A ACB.")
        sheet.set_text(own, _rerate(sheet.text(own), it.af, min(it.at or it.af, it.af), it.btype, it.poles))
        sheet.done.append("changed the Incoming")

    # ---- busbar: "busbar 3200A" / "aluminium busbar"
    elif re.search(r"BUS\s*-?\s*BAR", t):
        bus = next((r for r in sheet.rows if "BUS" in r.keys), None)
        if bus is None:
            raise TextSldError("There is no busbar row in these rows. Add one, for example: add 1 set 2500A copper busbar.")
        d = sheet.text(bus)
        amp = re.search(r"(\d{2,4})\s*A\b", t)
        if amp:
            d = AMP_RE.sub(f"{amp.group(1)}A", d, count=1) if AMP_RE.search(d) else f"{amp.group(1)}A {d}"
        if re.search(r"ALUMIN|\bAL\b", t):
            d = re.sub(r"(?i)\bcopper\b|\bcu\b", "Aluminium", d) if re.search(r"(?i)copper|\bcu\b", d) else d + " Aluminium"
        elif re.search(r"COPPER|\bCU\b", t):
            d = re.sub(r"(?i)\balumini?um\b|\bal\b", "Copper", d) if re.search(r"(?i)alumin|\bal\b", d) else d + " Copper"
        sheet.set_text(bus, d)
        sheet.done.append("changed the busbar")

    # ---- "change all 100A MCCB to 125A"
    elif re.search(r"\bALL\b", t) and re.search(r"\bTO\b", t):
        left, right = re.split(r"\bTO\b", t, maxsplit=1)
        a, b = classify(left), classify(right)
        n = 0
        if a.af and b.af:
            for r in sheet.rows:
                if any(re.fullmatch(r"F\d+", k) for k in r.keys) and sheet.kind(r) == "breaker":
                    it = classify(sheet.text(r))
                    if it.af == a.af and (not a.btype or it.btype == a.btype):
                        sheet.set_text(r, _rerate(sheet.text(r), b.af, min(b.at or b.af, b.af)))
                        n += 1
        sheet.done.append(f"changed {n} row(s) from {a.af}A to {b.af}A")

    if not sheet.done:
        raise TextSldError("I could not read that change. Try: add 2 nos 63A TPN MCCB, remove F3, "
                           "change F2 to 200A, add ELR to F1, add ZCT to the incoming, busbar 3200A, or page A0. "
                           "Or press Edit on Your Excel and change the rows.")
    rows_changed = [r.cells for r in sheet.rows] != rows
    reply = ("Done in your Excel: " if rows_changed else "Done: ") + "; ".join(sheet.done) + "."
    return [r.cells for r in sheet.rows], [r.mark for r in sheet.rows], reply, sheet.page
