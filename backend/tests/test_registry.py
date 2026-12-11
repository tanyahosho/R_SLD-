"""Checks for config/components.yaml + registry.py:  python -m tests.test_registry  (run from backend/)."""
import tempfile
from pathlib import Path

import yaml

import registry
from registry import CONFIG_FILE, RegistryError, _load
from schema import enum_values


def _temp_registry(edit) -> registry.Registry:
    """Load a changed copy of components.yaml (the real file is not touched)."""
    data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
    edit(data)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "components.yaml"
        p.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return _load(p)


def test_file_loads_and_covers_app_types():
    reg = registry.get()
    assert len(reg.breakers) >= 8
    for key in ("feeder_types", "incomer_breakers", "bus_coupler_breakers"):
        for v in enum_values(key):
            assert registry.breaker(v), f"{key} {v} has no entry in components.yaml"


def test_many_names_one_component():
    same = {
        "RCCB": ["40A 4P RCCB", "25A ELCB", "RESIDUAL CURRENT CIRCUIT BREAKER 40A"],
        "FUSE_SWITCH": ["100A HRC FUSE", "100A SFU", "100A FSU", "SWITCH FUSE UNIT 63A", "FUSE SWITCH 200A"],
        "ISOLATOR": ["63A ISOLATOR", "63A SWITCH DISCONNECTOR", "LOAD BREAK SWITCH 100A"],
        "ACB": ["1600AF/ 1600AT 4P ACB", "AIR CIRCUIT BREAKER 2000A"],
        "MCCB": ["250AF/ 200AT TPN MCCB", "MOULDED CASE CIRCUIT BREAKER 100A", "MOLDED CASE BREAKER"],
    }
    for cid, texts in same.items():
        for t in texts:
            assert registry.breaker_type(t) == cid, (t, registry.breaker_type(t))
    for t in ("ZCT", "ZOCT", "CBCT", "CORE BALANCE CT", "ZERO SEQUENCE CT", "ZERO PHASE CT"):
        assert registry.has_kind(t, "zct"), t
    for t in ("ELR", "EFR", "RCM", "EARTH LEAKAGE RELAY"):
        assert registry.has_kind(t, "elr"), t


def test_priority_and_plural():
    assert registry.breaker_type("32A RCBO") == "RCBO"      # not MCB / RCCB
    assert registry.breaker_type("100A MCCB") == "MCCB"     # not MCB
    assert registry.has_kind("WITH RELAYS", "relay")        # plural S is accepted
    assert registry.has_kind("INDICATING LAMPS", "lamp")


def test_skip_in_drawings():
    # a plain FUSE in a prompt is a fuse switch; on a drawing it is a meter tap fuse
    assert registry.breaker_type("100A FUSE") == "FUSE_SWITCH"
    assert registry.breaker_type("2A FUSE", drawing=True) == ""
    # "63A TPN ISOL" on a drawing is the local isolator at the load
    assert registry.breaker_type("63A TPN ISOL") == "ISOLATOR"
    assert registry.breaker_type("63A TPN ISOL", drawing=True) == ""
    # "EARTH LEAKAGE RELAY" on a drawing is ELR only, not a protection relay
    reg = registry.get()
    assert reg.drawing_tag("EARTH LEAKAGE RELAY", "ELR")
    assert not reg.drawing_tag("EARTH LEAKAGE RELAY", "PROTECTION")


def test_unknown_is_not_guessed():
    assert registry.find("63A TPN XYZ-BREAKER") == []
    assert registry.breaker_type("63A TPN XYZ-BREAKER") == ""
    import text_sld
    it = text_sld.classify("2 nos 63A TPN XYZ-BREAKER")
    assert it.kind == "note"   # reported as "Not drawn", never turned into a breaker


def test_new_word_needs_only_yaml():
    """A consultant writes 'XYZ-BREAKER' for an MCCB: one word in the yaml, no code change."""
    reg = _temp_registry(lambda d: d["components"]["MCCB"]["words"].append("XYZ-BREAKER"))
    assert reg.breaker_type("63A TPN XYZ-BREAKER") == "MCCB"


def test_new_component_needs_only_yaml():
    """A new component that looks like an existing one is drawn and costed from the yaml alone."""
    def add(d):
        comps = {"MCCB_TAPOFF": {"name": "MCCB tap-off unit", "category": "breaker",
                                 "words": ["TAP OFF MCCB", "MCCB TAP OFF"], "shape": "bump",
                                 "label": "MCCB TAP-OFF", "rating_style": "af_at", "bom": ["handle"]}}
        comps.update(d["components"])   # first in the file = wins over plain MCCB
        d["components"] = comps
    reg = _temp_registry(add)
    old = registry._current
    registry._current = reg
    try:
        assert reg.breaker_type("100A TAP OFF MCCB") == "MCCB_TAPOFF"
        assert reg.breaker_type("100A MCCB") == "MCCB"
        from renderer import breaker_label
        assert breaker_label("MCCB_TAPOFF", 100, 80, 4) == "100AF/\n80AT\nTPN\nMCCB TAP-OFF"
        assert registry.shape("MCCB_TAPOFF") == "bump" and registry.bom_flag("MCCB_TAPOFF", "handle")
    finally:
        registry._current = old


def test_mistakes_are_refused_with_a_clear_message():
    cases = [
        (lambda d: d["components"]["ELR"]["words"].append("MCCB"), "listed under both"),
        (lambda d: d["components"]["ACB"].update(patterns=["(unclosed"]), "not a valid regular expression"),
        (lambda d: d["components"]["ELR"].update(kind="relayy"), "kind 'relayy' is not known"),
        (lambda d: d["components"]["MCB"].update(skip_in_drawings=["NOPE"]), "skip_in_drawings"),
        (lambda d: d["components"]["MCB"].update(colour="red"), "Extra inputs"),
        (lambda d: d["components"]["MCB"].pop("shape"), "needs a shape"),
    ]
    for edit, msg in cases:
        try:
            _temp_registry(edit)
        except RegistryError as e:
            assert msg in str(e), (msg, str(e))
        else:
            raise AssertionError(f"not refused: {msg}")


def test_edit_pdf_symbols_unchanged():
    import pdf_commands
    assert [s["key"] for s in pdf_commands.symbol_list()] == [
        "acb", "mccb", "rcbo", "rccb", "mcb", "mpcb", "fuse", "isolator", "ammeter", "md_ammeter", "voltmeter", "kwh", "kw",
        "mfm", "pf", "hz", "as", "vs", "dm", "ems", "elr", "zct", "ct", "pqm", "spd", "idmtl", "st", "lamps", "ats",
        "dpm", "pmm", "bms", "delr", "defr", "uv", "pw", "relay", "time_switch", "ats_bypass", "interlock", "contactor",
        "tou", "photocell", "trip_light", "spd_cartridge", "esp", "bi", "mccb_plugin", "mccb_motor"]
    assert pdf_commands.to_target("phase indicating").text == "lamps"
    assert pdf_commands.parse("replace MCCB with ACB").target.kind == "text"   # breakers are found by their label
    assert pdf_commands.to_target("ammeter selector switch").text == "as"
    assert pdf_commands.to_target("maximum demand").kind == "text"   # skip_in_edit_pdf
    assert pdf_commands.to_target("maximum demand ammeter").text == "md_ammeter"
    assert pdf_commands.parse("replace MCCB with ammeter").target.of == "mccb"   # a label that names a breaker


def _edit_page():
    """A small drawing: an MCCB bump with its label, a single ammeter, a maximum demand ammeter
    (A A A in a row) and a title block cell "REV. A"."""
    import math

    import pymupdf
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=300)
    pg.draw_line((50, 20), (50, 85))
    arc = [(a / 8 - 0.5) * math.pi for a in range(9)]       # half circle bulging right, on the wire
    pg.draw_polyline([(50 + 5 * math.cos(t), 90 + 5 * math.sin(t)) for t in arc])
    pg.draw_line((50, 95), (50, 140))
    pg.insert_text((57, 93), "MCCB", fontsize=7)
    for cx in (150, 250, 268, 286):
        pg.draw_circle((cx, 60), 4.5)
        pg.insert_text((cx - 2.3, 62.5), "A", fontsize=7)
    pg.draw_line((254.5, 60), (263.5, 60))
    pg.draw_line((272.5, 60), (281.5, 60))
    pg.insert_text((120, 62.5), "0-630A", fontsize=7)              # the single ammeter's range
    pg.insert_text((150, 120), "0-500V", fontsize=7)               # a far away label that must stay
    pg.draw_rect(pymupdf.Rect(330, 240, 370, 285))
    pg.insert_text((335, 252), "REV.", fontsize=7)
    pg.insert_text((340, 278), "A", fontsize=20)
    return doc


def test_edit_pdf_meters_and_labels():
    import pymupdf

    import pdf_commands
    import pdf_editor as pe
    doc = _edit_page()
    pe._ocr_pages["t"] = set()

    def find(d, key):
        pe._cache.clear()
        return pe._find("t", 0, d, [0], pdf_commands.symbol(key), None)

    assert len(find(doc, "ammeter")) == 1           # not the A A A row, not the "REV. A" cell
    assert len(find(doc, "md_ammeter")) == 1
    # an MCCB found by its label becomes a whole ammeter (circle + A) on the wire
    pe._cache.clear()
    cmd = pdf_commands.parse("replace MCCB with ammeter")
    changes = pe._build("t", 0, doc, cmd, [0], None, None)
    assert len(changes) == 1
    pe._apply_ops(doc, changes)
    out = pymupdf.open("pdf", doc.tobytes())
    hits = find(out, "ammeter")
    assert len(hits) == 2
    assert any(abs((h.rect.tl + h.rect.br).x / 2 - 50) < 1.5 for h in hits)   # centred on the wire
    assert "MCCB" not in out[0].get_text()
    # a symbol replaced by a maximum demand ammeter is found as one again
    pe._cache.clear()
    changes = pe._build("t", 0, out, pdf_commands.parse("replace ammeter with maximum demand ammeter"), [0], None, None)
    assert len(changes) == 2
    pe._apply_ops(out, changes)
    out2 = pymupdf.open("pdf", out.tobytes())
    assert len(find(out2, "md_ammeter")) == 3 and len(find(out2, "ammeter")) == 0


def test_pdf_unknown_label_is_reported():
    import pymupdf

    import pdf_reader
    doc = pymupdf.open()
    pg = doc.new_page(width=1200, height=800)
    for x, y, s in [(100, 600, "800AF/ 800AT\nTPN ACB"), (300, 300, "100AF/ 100AT\nTPN MCCB"),
                    (400, 300, "100AF/ 100AT\nTPN MCCB"), (600, 300, "63A\nTPN\nXYZ-BREAKER")]:
        for i, line in enumerate(s.split("\n")):
            pg.insert_text((x, y + i * 12), line, fontsize=10)
    log = registry.UNRECOGNIZED_LOG
    saved = log.read_bytes() if log.exists() else None
    try:
        (_, sld, notes, _), = pdf_reader.read(doc.tobytes(), "t.pdf")
    finally:  # keep the real log free of test rows
        if saved is None:
            log.unlink(missing_ok=True)
        else:
            log.write_bytes(saved)
    assert [f.type for s in sld.sections for f in s.feeders] == ["MCCB", "MCCB"]
    assert any("Not recognized" in n and "XYZ-BREAKER" in n for n in notes)



def test_edit_pdf_ratings_go_with_their_symbol():
    import pymupdf

    import pdf_commands
    import pdf_editor as pe
    pe._ocr_pages["t"] = set()
    assert pdf_commands.rating_of("add 63a tpn mccb") == "63A TPN"
    assert pdf_commands.parse("add a voltmeter next to the ammeter").new.rating == ""
    assert pdf_commands.parse("add 2A fuse next to the ammeter").new.rating == "2A"
    # removing the ammeter takes its range text, not other labels
    doc = _edit_page()
    pe._cache.clear()
    changes = pe._build("t", 0, doc, pdf_commands.parse("replace ammeter with zct"), [0], None, None)
    pe._apply_ops(doc, changes)
    text = doc[0].get_text()
    assert "0-630A" not in text and "0-500V" in text and "ZCT" in text
    # a new symbol carries a rating only when the prompt gives one
    for prompt, rating in (("add 2A fuse next to the voltmeter", "2A"), ("add fuse next to the voltmeter", None)):
        doc = _edit_page()
        doc[0].insert_text((200, 200), "V", fontsize=7)
        doc[0].draw_circle((202, 197.5), 4.5)
        pe._cache.clear()
        changes = pe._build("t", 0, doc, pdf_commands.parse(prompt), [0], None, None)
        texts = [o["text"] for c in changes for o in c.ops if o["op"] == "text"]
        assert texts == ([rating] if rating else []), (prompt, texts)


def test_edit_pdf_ct_found_by_its_label():
    """A CT is a '3' coil with its name beside it ("1500/5A CT CL0.5"), not a letter in a circle."""
    import math

    import pymupdf

    import pdf_commands
    import pdf_editor as pe
    pe._ocr_pages["t"] = set()
    doc = pymupdf.open()
    pg = doc.new_page(width=300, height=200)
    pg.draw_line((100, 20), (100, 180))
    for cy in (97, 103):        # the '3': two small arcs on the right of the wire
        pg.draw_polyline([(100 + 3 * math.cos(t), cy + 3 * math.sin(t))
                          for t in [(a / 6 - 0.5) * math.pi for a in range(7)]])
    pg.insert_text((106, 96), "1500/5A", fontsize=7)
    pg.insert_text((106, 104), "CT CL0.5", fontsize=7)
    pg.insert_text((106, 112), "15VA", fontsize=7)
    pg.insert_text((200, 150), "SPARE", fontsize=7)
    for prompt in ("remove ct", "remove the current transformer"):
        pe._cache.clear()
        changes = pe._build("t", 0, doc, pdf_commands.parse(prompt), [0], None, None)
        assert len(changes) == 1, prompt
    out = pymupdf.open("pdf", doc.tobytes())
    pe._apply_ops(out, changes)
    text = out[0].get_text()
    assert "CT" not in text and "1500/5A" not in text and "15VA" not in text and "SPARE" in text


def test_edit_pdf_every_symbol_is_drawn_and_found_again():
    """Each Edit PDF symbol (the user's whole symbol sheet) is drawn, then found again as itself."""
    import pymupdf

    import pdf_commands
    import pdf_editor as pe
    pe._ocr_pages["rt"] = set()
    keys = list(pdf_commands.SYMBOLS)
    doc = pymupdf.open()
    doc.new_page(width=900, height=800)
    spot = {k: (80 + (i % 6) * 140, 60 + (i // 6) * 75) for i, k in enumerate(keys)}
    for k, (x, y) in spot.items():
        pe._cache.clear()
        cmd = pdf_commands.Command("add", new=pdf_commands.symbol(k), in_selection=True)
        pe._apply_ops(doc, pe._build("rt", 0, doc, cmd, [0], None, (0, pymupdf.Rect(x - 1, y - 1, x + 1, y + 1))))
        doc = pymupdf.open("pdf", doc.tobytes())
    missing = []
    for k, (x, y) in spot.items():
        pe._cache.clear()
        t = pdf_commands.as_target(pdf_commands.symbol(k))
        hits = [pe._device_hit("rt", 0, doc, h, t.of or t.text) for h in pe._find("rt", 0, doc, [0], t, None)]
        if not any(abs((h.rect.x0 + h.rect.x1) / 2 - x) < 45 and abs((h.rect.y0 + h.rect.y1) / 2 - y) < 30
                   for h in hits):
            missing.append(k)
    assert not missing, missing

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok ", name)
    print("all ok")
