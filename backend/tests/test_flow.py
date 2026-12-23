"""Quick checks: python -m tests.test_flow  (run from backend/)."""
import json
from pathlib import Path

from bom_engine import build_bom
from schema import SLD
from sld_builder import build_sld
from steps import apply_answer, new_state, next_step
from validator import validate

HERE = Path(__file__).parent


def run(script):
    s = new_state()
    for sid, v in script:
        st = next_step(s)
        # components added from the app (config/user_components.yaml) add an extras question:
        # answer it with none so the script stays the same whatever the user has added
        while st["id"] != sid and st["id"].endswith("extras") and st["input"] == "multi":
            s = apply_answer(s, st["id"], [])
            st = next_step(s)
        assert st["id"] == sid, f"expected {sid}, got {st['id']}"
        s = apply_answer(s, sid, v)
    return s


BASE = [("mode", "guided"), ("project_name", ""), ("page_size", "A4"), ("orientation", "landscape"),
        ("source", "LT_SUPPLY"), ("voltage", "415V_3PH")]


def test_two_bus_flow():
    s = run(BASE + [
        ("busbar_count", 2), ("busbar_rating", 1250), ("material", "AL"), ("neutral", "FULL"),
        ("section_type", "INCOMING"), ("section_kind", "INCOMER"), ("sec.breaker", "ACB"), ("sec.rating_a", 1250), ("sec.trip_a", 1000),
        ("sec.poles", 4), ("sec.ct_ratio", "1250/5A"), ("sec.mfm", False), ("sec.av_meters", True),
        ("sec.lamps", True), ("sec.spd", False), ("sec.protection", True),
        ("busbar_section", "BS1"),
        ("section_type", "INCOMING"), ("section_kind", "BUS_COUPLER"), ("sec.breaker", "ACB"), ("sec.rating_a", 1250), ("sec.trip_a", 1250),
        ("sec.poles", 4),
        # fuse switch: no trip question
        ("section_type", "OUTGOING"), ("section_kind", "OUTGOING"), ("sec.type", "FUSE_SWITCH"), ("sec.rating_a", 200), ("sec.poles", 3),
        ("sec.extras", []), ("sec.quantity", 2), ("sec.load_name", "Lift"), ("sec.load_type", "LOAD"),
        # MCCB: trip + extras
        ("more", "__more__"), ("sec.type", "MCCB"), ("sec.rating_a", 250), ("sec.trip_a", 200), ("sec.poles", 4),
        ("sec.extras", ["METERING", "ELR"]), ("sec.quantity", 1), ("sec.load_name", "Pump CP"), ("sec.load_type", "MCC"),
        ("more", "__close__"), ("busbar_section", "BS2"),
        ("section_type", "__done__"), ("sec.wp_normal", "NORMAL"), ("sec.enclosure_type", "AUTO"), ("sec.header", False), ("section_type", "__done__"),
    ])
    assert next_step(s)["id"] == "review"
    sld = build_sld(s)
    assert [x.type for x in sld.sections] == ["INCOMER", "BUS_COUPLER", "OUTGOING", "OTHER"]
    assert [x.busbar_section for x in sld.sections] == ["BS1", "BS1", "BS2", "BS1"]
    assert len(sld.sections[2].feeders) == 3
    f = sld.sections[2].feeders[2]
    assert (f.trip, f.extras, f.load_type) == (200, ["ELR", "METERING"], "MCC")  # extras kept in fixed order
    assert sld.sections[0].params.trip == 1000
    assert validate(sld).ok, validate(sld).errors
    items = {l.item for l in build_bom(sld)}
    assert {"Earth leakage relay (ELR)", "Digital meter (DM)", "IDMTL overcurrent relay (O/C)"} <= items


def test_multi_and_trip_steps():
    from steps import normalize_local
    s = run(BASE + [("busbar_count", 1), ("busbar_rating", 400), ("material", "CU"), ("neutral", "HALF"),
                    ("section_type", "OUTGOING"), ("section_kind", "OUTGOING"), ("sec.type", "MCCB"), ("sec.rating_a", 160)])
    st = next_step(s)
    assert st["id"] == "sec.trip_a" and st["options"][0]["label"] == "Same as frame (160A)"
    s = apply_answer(s, "sec.trip_a", 160)
    s = apply_answer(s, "sec.poles", 4)
    st = next_step(s)
    assert st["input"] == "multi"
    assert normalize_local(st, "elr, lamps") == ["ELR", "LAMPS"]
    assert normalize_local(st, "none") == []


def test_trip_above_frame_is_error():
    sld = SLD.model_validate({"busbar_sections": [{"id": "BS1", "rating_a": 400}], "sections": [
        {"id": "S1", "type": "INCOMER", "params": {"breaker": "MCCB", "rating_a": 400}},
        {"id": "S2", "type": "OUTGOING", "feeders": [
            {"id": "F1", "type": "MCCB", "rating_a": 100, "trip_a": 125, "poles": 4}]}]})
    assert any("above the frame" in e for e in validate(sld).errors)


def test_sample_bom():
    sld = SLD.model_validate(json.loads((HERE / "sample_sld.json").read_text()))
    lines = build_bom(sld)
    phase = next(l for l in lines if l.item == "Copper busbar, phase")
    assert phase.spec.startswith("80x10")
    assert validate(sld).ok


def test_check_endpoint_suggests_fix():
    """Review step: errors + a suggested fix come back BEFORE Generate."""
    from fastapi.testclient import TestClient
    import app as A
    s = run(BASE + [("busbar_count", 1), ("busbar_rating", 400), ("material", "CU"), ("neutral", "HALF"),
                    ("section_type", "OUTGOING"), ("section_kind", "OUTGOING"), ("sec.type", "MCCB"), ("sec.rating_a", 100), ("sec.trip_a", 100),
                    ("sec.poles", 4), ("sec.extras", []), ("sec.quantity", 1), ("sec.load_name", "DB-1"),
                    ("sec.load_type", "DB"), ("more", "__close__"), ("section_type", "__done__"), ("sec.wp_normal", "NORMAL"), ("sec.enclosure_type", "AUTO"), ("sec.header", False), ("section_type", "__done__")])
    out = TestClient(A.app).post("/api/wizard/check", json={"state": s}).json()
    assert any("no Incoming" in e for e in out["errors"])  # nothing generated, nothing rendered
    assert out["suggestion"] and out["suggestion"]["fixes"]
    assert validate(SLD.model_validate(out["suggestion"]["sld"])).ok


def test_small_motor_star_delta_is_fixed():
    """0.75 kW on Star-Delta: warning + fix to DOL; panel shows only the MCCB feeding the CP."""
    from fastapi.testclient import TestClient
    import app as A
    s = run(BASE + [("busbar_count", 1), ("busbar_rating", 400), ("material", "CU"), ("neutral", "HALF"),
                    ("section_type", "INCOMING"), ("sec.breaker", "MCCB"), ("sec.rating_a", 400), ("sec.trip_a", 400),
                    ("sec.poles", 4), ("sec.ct_ratio", "400/5A"), ("sec.mfm", True), ("sec.av_meters", False),
                    ("sec.lamps", False), ("sec.spd", False), ("sec.protection", False),
                    ("section_type", "OUTGOING"), ("section_kind", "MOTOR_FEEDER"), ("sec.kw", 0.75), ("sec.starter", "STAR_DELTA"),
                    ("sec.extras", ["ELR"]), ("sec.quantity", 2), ("sec.load_name", "Sump Pump"),
                    ("more", "__close__"), ("section_type", "__done__"), ("sec.wp_normal", "NORMAL"), ("sec.enclosure_type", "AUTO"), ("sec.header", False), ("section_type", "__done__")])
    out = TestClient(A.app).post("/api/wizard/check", json={"state": s}).json()
    assert not out["errors"] and any("Star-Delta" in w for w in out["warnings"])
    fixed = SLD.model_validate(out["suggestion"]["sld"])
    assert [m.starter for m in fixed.sections[1].motors] == ["DOL", "DOL"]
    assert fixed.sections[1].motors[0].extras == ["ELR"]
    lines = build_bom(fixed)
    assert any(l.item == "MCCB" and "feeds Sump Pump CP" in l.spec for l in lines)
    assert any(l.item == "Earth leakage relay (ELR)" for l in lines)


def test_other_section():
    """Every panel gets an Other section: Done asks for it, and the BOM has one Other group."""
    s = run(BASE + [("busbar_count", 1), ("busbar_rating", 160), ("material", "CU"), ("neutral", "FULL"),
                    ("section_type", "INCOMING"), ("sec.breaker", "MCCB"), ("sec.rating_a", 160), ("sec.trip_a", 160),
                    ("sec.poles", 4), ("sec.ct_ratio", "160/5A"), ("sec.mfm", False), ("sec.av_meters", False),
                    ("sec.lamps", False), ("sec.spd", False), ("sec.protection", True),
                    ("section_type", "OUTGOING"), ("section_kind", "OUTGOING"), ("sec.type", "MCB"), ("sec.rating_a", 32),
                    ("sec.poles", 1), ("sec.extras", ["ELR"]), ("sec.quantity", 6), ("sec.load_name", "Lighting"),
                    ("sec.load_type", "LOAD"), ("more", "__close__"),
                    ("section_type", "__done__"), ("sec.wp_normal", "WP"), ("sec.enclosure_type", "AUTO"),
                    ("sec.header", True), ("sec.header_csa", 630), ("sec.header_qty", 1), ("sec.header_desc", ""),
                    ("section_type", "__done__")])
    assert next_step(s)["id"] == "review"
    sld = build_sld(s)
    assert validate(sld).ok, validate(sld).errors
    from other import other_details
    d = other_details(sld)
    assert d["enclosure"]["enclosure_type"] == "COSMOS" and d["enclosure"]["wp_normal"] == "WP"
    assert d["testing"] == {"EF": 0, "OCR": 0, "EF_OCR": 1, "ELR": 6}
    assert d["busduct_header"]["cross_sectional_area_mmsq"] == 630
    lines = build_bom(sld)
    other = [l for l in lines if l.section_id == "S3"]
    items = {l.item for l in other}
    assert {"Busduct header", "Testing – earth leakage relay (ELR)", "Enclosure, Cosmos (modular DB)"} <= items
    assert not any(l.item.startswith("Enclosure") for l in lines if l.section_id != "S3")  # one enclosure per panel
    import tempfile
    from exporter import export_bom
    xlsx = export_bom(sld, lines, Path(tempfile.gettempdir()) / "test_other_bom.xlsx")  # every category exports
    xlsx.unlink()


def test_edit_uploaded_sld():
    """Edit SLD: an SLD opens as review sections and builds back unchanged; edits then apply."""
    from sld_builder import sld_to_state
    for name in ("sample_sld.json", "two_bus.json"):
        sld = SLD.model_validate(json.loads((HERE / name).read_text()))
        st = sld_to_state(sld)
        assert next_step(st)["id"] == "review"
        a, b = sld.model_dump(), build_sld(st).model_dump()
        a["project"]["date"] = b["project"]["date"]
        assert a == b, name
    # remove one feeder of a group, change a rating, delete a section
    out = next(s for s in st["sections"] if s["type"] == "OUTGOING")
    g = out["groups"][0]
    before = sum(len(s.feeders) for s in build_sld(st).sections)
    g["quantity"] = max(1, g["quantity"] - 1) if g["quantity"] > 1 else g["quantity"]
    g["rating_a"] = 250
    g["trip_a"] = 250 if g["type"] == "MCCB" else None
    new = build_sld(st)
    assert any(f.rating_a == 250 for s in new.sections for f in s.feeders)
    assert sum(len(s.feeders) for s in new.sections) <= before
    st["sections"] = [s for s in st["sections"] if s is not out]
    assert len(build_sld(st).sections) == len(new.sections) - 1


def _multi_board_xlsx() -> bytes:
    """A BOM like a consultant's "BOM by Board" workbook: title row, Board / Section / Item / Specification /
    Qty / Feeder columns, two boards, and a summary sheet that is not a BOM."""
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Board Summary"
    ws.append(["Building sub boards - summary"])
    ws.append(["Board", "Location", "Busbar (A)"])
    ws.append(["SB.1", "L1", 250])
    ws = wb.create_sheet("BOM by Board")
    ws.append(["Bill of Materials by board - read from the SLD drawing"])   # a title, not the header row
    ws.append([])
    ws.append(["Sr No", "Board", "Section", "Item", "Specification", "Qty", "Unit", "Status", "Feeder / Tag"])
    rows = [
        ("SB.1", "Incoming", "MCCB 4P", "250AF/250AT, 36kA", 1, "Incomer"),
        ("SB.1", "Incoming", "Zero-sequence CT (ZCT)", "For incomer", 1, "Incomer"),
        ("SB.1", "Incoming", "Shunt trip coil", "For incomer MCCB", 1, "Incomer"),
        ("SB.1", "Incoming", "Digital meter (DM)", "With BMS interface", 1, "Incomer"),
        ("SB.1", "Incoming", "Control fuse", "2A", 1, "Incomer - lamps"),
        ("SB.1", "Outgoing", "MCCB TPN", "63AF/63AT", 1, "DB.L1.EXT.OGB-1"),
        ("SB.1", "Outgoing", "Earth leakage relay (ELR)", "Outgoing feeder", 1, "DB.L1.EXT.OGB-1"),
        ("SB.1", "Outgoing", "MCCB TPN", "100AF/100AT", 1, "DB.L1.M&E-1"),
        ("SB.1", "Others (field)", "Isolator TP", "63A, at the AHU", 1, "AHU-1"),
        ("SB.2", "Incoming", "MCCB 4P", "160AF/160AT, 25kA", 1, "Incomer"),
        ("SB.2", "Outgoing", "MCCB TPN", "63AF/63AT", 2, "DB.L2.CA"),
    ]
    for i, (board, sec, item, spec, qty, tag) in enumerate(rows, 1):
        ws.append([i, board, sec, item, spec, qty, "Nos", "Firm", tag])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_excel_multi_board():
    import text_sld
    panels = text_sld.from_excel(_multi_board_xlsx(), "SLD_BOM.xlsx")
    assert [p["name"] for p in panels] == ["SB.1", "SB.2"], [p["name"] for p in panels]   # summary sheet left out
    sb1 = SLD.model_validate(panels[0]["sld"])
    inc = next(s for s in sb1.sections if s.type == "INCOMER").params
    assert (inc.breaker, inc.rating_a, inc.trip_a) == ("MCCB", 250, 250)     # rating from the Specification column
    # ZCT + shunt trip on the incomer = earth leakage group (not IDMTL protection); "MCCB 4P" stays 4P; DM -> BMS
    assert inc.elr and not inc.protection and inc.pole_text == "4P" and inc.dm_link == "BMS", inc
    feeders = [f for s in sb1.sections for f in s.feeders]
    assert [(f.rating_a, f.load_name) for f in feeders] == [(63, "DB.L1.EXT.OGB-1"), (100, "DB.L1.M&E-1")], feeders
    notes = " ".join(panels[0]["notes"])
    assert "Control fuse" in notes and "outside the board" in notes            # not drawn, but listed


def test_render_set():
    import tempfile
    import renderer
    import text_sld
    slds = [SLD.model_validate(p["sld"]) for p in text_sld.from_excel(_multi_board_xlsx(), "x.xlsx")]
    slds += [SLD.model_validate(json.loads((HERE / "sample_sld.json").read_text()))]
    out = Path(tempfile.mkdtemp()) / "set.jpg"
    pdf, jpgs, names = renderer.render_set(slds, out, "A3", "landscape", "Test set", "OL-TEST")
    assert pdf.exists() and all(j.exists() and j.with_name(f"{j.stem}_s.jpg").exists() for j in jpgs)
    assert sum(len(n) for n in names) == 3 and len(names) == len(jpgs)        # every panel drawn once


def test_excel_lamps_and_their_fuse():
    """6 indicating lights under 3 fuse ways are 2 sets (L1 L2 L3 + 2A fuse); the 2A fuse row marks the fuse of
    each set and the lights row only the lamps, never both."""
    import excel_edit
    import text_sld
    header = ["Qty", "Description"]
    rows = [["1 No", "1600A 4P ACB 65KA"], ["3 Nos", "150A KNIFE FUSE LINK"], ["6 Nos", "2A FUSE C/W HOLDER"],
            ["6 Nos", "INDICATING LIGHTS"], ["4 Nos", "6A FUSE C/W HOLDER"], ["1 No", "6A 4P MCB TYPE C 10KA"]]
    p = text_sld.from_rows("P", "S", header, rows)
    links = p["links"]
    assert links["2"] == ["F1.LFU|F1:LAMPS", "F2.LFU|F2:LAMPS"], links          # the 2A fuse of each set
    assert links["3"] == ["F1.LAMP|F1:LAMPS", "F2.LAMP|F2:LAMPS"], links        # the lamps only
    assert "4" not in links and any("6A FUSE" in n for n in p["notes"])        # a 6A control fuse is not drawn
    extras = [f.extras for s in SLD.model_validate(p["sld"]).sections for f in s.feeders]
    assert extras[:3] == [["LAMPS"], ["LAMPS"], []], extras
    # taking out a way with lamps takes its share of the lamp and fuse rows
    rows2, _, _, _ = excel_edit.edit_rows(header, rows, [""] * len(rows), links, "remove F1")
    assert [r[0] for r in rows2[1:4]] == ["2 Nos", "3 Nos", "3 Nos"], rows2


def test_excel_control_fuse_by_tag():
    """A control fuse whose Feeder / Tag says "DM" is the DM's supply fuse: it marks that fuse and its rating is drawn."""
    import text_sld
    header = ["Item", "Specification", "Qty", "Feeder / Tag"]
    rows = [["MCCB 4P", "250AF/250AT, 36kA", "1", "Incomer"], ["Metering CT", "250/5A, CL 0.5, 15VA", "4", "Incomer"],
            ["Digital meter (DM)", "With BMS interface", "1", "Incomer"], ["Control fuse", "4A", "1", "Incomer - DM"],
            ["Phase indicator lamp", "L1 / L2 / L3", "3", "Incomer"], ["Control fuse", "2A", "1", "Incomer - lamps"],
            ["MCCB TPN", "63AF/63AT", "1", "DB-1"]]
    p = text_sld.from_rows("SB", "S", header, rows)
    assert p["links"]["3"] == ["S1.MFU|S1:DM_R"], p["links"]
    assert p["links"]["5"] == ["S1.LFU|S1:LAMPS_B"], p["links"]
    prm = SLD.model_validate(p["sld"]).sections[0].params
    assert (prm.meter_fuse_a, prm.lamp_fuse_a) == (4, 2), prm



def test_incoming_lamps_follow_qty():
    """14 indicating lights on the Incoming draw 5 sets of L1 L2 L3, and every lights row marks its own sets
    (a second lights row, added or renamed, never points at the first row's set)."""
    import text_sld
    header = ["Qty", "Description"]
    rows = [["1 No", "1600A 4P ACB 65KA"], ["14 Nos", "phase indicating light"], ["3 Nos", "INDICATING LIGHTS"],
            ["1 No", "6A SPN MCB"]]
    p = text_sld.from_rows("P", "S", header, rows)
    assert SLD.model_validate(p["sld"]).sections[0].params.lamp_sets == 6
    assert [k.split("|")[0] for k in p["links"]["1"]] == ["S1.LAMP", "S1.LAMP_2", "S1.LAMP_3", "S1.LAMP_4", "S1.LAMP_5"]
    assert [k.split("|")[0] for k in p["links"]["2"]] == ["S1.LAMP_6"], p["links"]


def test_new_row_qty_ignores_a_heading_in_the_qty_column():
    import excel_edit
    sheet = excel_edit.Sheet(["Qty", "Description"], [excel_edit.Row(["GENERAL ITEMS", ""]), excel_edit.Row(["2 Nos", "X"])], 1, 0)
    assert sheet.fmt_qty(14) == "14 Nos" and sheet.fmt_qty(1) == "1 No"



def test_edited_row_to_a_second_lamp_fuse_draws_a_fuse():
    """A row edited to "Fuse for indicating lamps 2A" on a way whose lamps already have their fuse row is drawn
    as a fuse of its own (not as the lamps its words also name)."""
    import text_sld
    header = ["Item", "Specification", "Qty", "Feeder / Tag"]
    rows = [["MCCB 4P", "160AF/100AT, 25kA", "1", "Incomer"],
            ["MCCB TPN", "63AF/63AT", "1", "DB-1"], ["Fuse for indicating lamps", "2A", "1", "DB-1"],
            ["Indicating lamp", "L1, L2, L3", "3", "DB-1"], ["Fuse for indicating lamps", "2A", "1", "DB-1"]]
    basis = [list(r) for r in rows]
    basis[2] = ["Indicating lamp", "L1, L2, L3", "3", "DB-1"]
    p = text_sld.from_rows("SB", "S", header, rows, "AUTO", basis)
    assert p["links"]["2"] == ["F1:C:FUSE~2"], p["links"]
    assert p["links"]["4"] == ["F1.LFU|F1:LAMPS"], p["links"]



def test_symbol_is_what_the_row_is_not_what_it_is_for():
    """"Fuse for indicating lamps" is a fuse, "Digital meter for indicating lamps" a DM: the words after "for"
    say what it serves. "c/w" keeps its words ("ATS c/w 2 way bypass" is the bypass ATS)."""
    import text_sld
    assert text_sld._any_comp("Fuse for indicating lamps 2A") == "FUSE_SWITCH"
    assert text_sld._any_comp("Digital meter for indicating lamps") == "DM"
    assert text_sld._any_comp("Indicating lamp L1, L2, L3") == "INDICATOR_LAMP"
    assert text_sld._any_comp("ATS c/w 2 way bypass") == "ATS_BYPASS"
    # every part a row names: "with" / "c/w" / "and" / "+" add parts, "for" does not
    named = text_sld._named_comps
    assert named("fuse with phase indicating light 2A") == ["LAMPSET"]
    assert named("Fuse for indicating lamps 2A") == ["FUSE"]
    assert named("MCB c/w indicating lamp") == ["MCB", "INDICATOR_LAMP"]
    assert named("Earth leakage relay with ZCT") == ["ELR", "ZCT"]
    assert named("ATS c/w 2 way bypass") == ["ATS_BYPASS"]
    assert named("Digital meter (DM) With BMS connection") == ["DM"]
    assert named("HRC fuse switch 63A") == ["FUSE_SWITCH"]
    assert named("xyz gadget") == ["BOX"]



def test_edited_surge_arrester_or_bms_row_replaces_its_own_part():
    """The arrester and its fuse are each their own symbol: either row edited is drawn in that one's place. A
    "BMS interface" row edited is drawn where the BMS box was (the DM "with BMS interface" row is the DM)."""
    import text_sld
    header = ["Section", "Item", "Specification", "Qty"]
    rows = [["Incoming", "MCCB", "160AF/160AT, 4P", "1"], ["Incoming", "Digital meter (DM)", "With BMS interface", "1"],
            ["Incoming", "BMS interface", "Link from DM to BMS", "1"], ["Incoming", "Control fuse", "4A", "1"],
            ["Incoming", "Lightning surge arrestor", "Class 2", "1"], ["Incoming", "Fuse for surge arrestor", "-", "1"],
            ["Outgoing", "MCCB", "63AF/63AT, TPN", "1"]]
    for row, want in ((4, "S1.SPD"), (5, "S1.SFU"), (2, "S1.EMS")):
        edited = [list(r) for r in rows]
        edited[row][1:3] = ["elr", ""]
        p = text_sld.from_rows("SB", "S", header, edited, "AUTO", [list(r) for r in rows])
        assert p["sld"]["swaps"].get(want) == [f"ELR~{row}", "elr"], (row, p["sld"]["swaps"], p["links"])
        assert p["links"][str(row)] == [want], p["links"]
    # an arrester's disconnect switch is its back-up (the fuse before it); a fuse row that says "(lamps)" is a fuse
    assert text_sld._sym_of(text_sld.classify("Surge arrestor disconnect switch")) == "SFU"
    it, _ = text_sld._row_item("Control fuse Rating not shown (lamps)", 1, "", "Incoming")
    assert it is not None and (it.kind, it.purpose) == ("control", "lamp")
    # two sets of lamps and two lamp fuse rows: each row is the fuse of its own set
    rows2 = [["Incoming", "MCCB", "160AF/160AT, 4P", "1"], ["Incoming", "Indicating lamp", "L1, L2, L3", "6"],
             ["Incoming", "Fuse for indicating lamps", "2A", "1"], ["Incoming", "Fuse for indicating lamps", "2A", "1"],
             ["Outgoing", "MCCB", "63AF/63AT, TPN", "1"]]
    p = text_sld.from_rows("SB", "S", header, rows2, "AUTO", [list(r) for r in rows2])
    assert [k.split("|")[0] for k in p["links"]["2"]] == ["S1.LFU"], p["links"]
    assert [k.split("|")[0] for k in p["links"]["3"]] == ["S1.LFU_2"], p["links"]


def test_edited_row_replaces_its_part_in_place():
    """A ZCT row edited to "fuse with phase indicating light 2A" is drawn where the ZCT was (SLD.swaps), not as
    a new symbol somewhere else; a row added in the table still gets a place of its own."""
    import text_sld
    header = ["Item", "Specification", "Qty", "Feeder / Tag"]
    rows = [["MCCB 4P", "160AF/100AT, 25kA", "1", "Incomer"],
            ["MCCB TPN", "63AF/63AT", "1", "DB-1"], ["Earth leakage relay (ELR)", "-", "1", "DB-1"],
            ["fuse with phase indicating light", "2A", "1", "DB-1"],
            ["Indicating lamp", "L1, L2, L3", "3", "DB-1"], ["Fuse for indicating lamps", "2A", "1", "DB-1"]]
    basis = [list(r) for r in rows]
    basis[3] = ["Zero-sequence CT (ZCT)", "-", "1", "DB-1"]
    p = text_sld.from_rows("SB", "S", header, rows, "AUTO", basis)
    assert p["links"]["3"] == ["F1.ZCT"], p["links"]
    # "fuse WITH lamps" is a set of lamps with its fuse, drawn where the ZCT was
    assert p["sld"]["swaps"] == {"F1.ZCT": ["LAMPSET~3", "fuse with phase indicating light 2A"]}, p["sld"]["swaps"]
    # changed into a part the drawing draws anyway (a contactor): still in place of the ZCT, not somewhere new
    rows2 = [list(r) for r in rows]
    rows2[3] = ["Contactor and timer", "-", "1", "DB-1"]
    p = text_sld.from_rows("SB", "S", header, rows2, "AUTO", basis)
    assert p["sld"]["swaps"] == {"F1.ZCT": ["CONTACTOR+TIME_SWITCH~3", "Contactor and timer -"]}, p["sld"]["swaps"]
    # the same part in other words (a CT ratio, "phase indicating lamps"): no swap, just read again
    rows3 = [list(r) for r in rows]
    rows3[3] = ["Zero sequence CT", "-", "1", "DB-1"]
    p = text_sld.from_rows("SB", "S", header, rows3, "AUTO", basis)
    assert not p["sld"]["swaps"], p["sld"]["swaps"]
    added = basis[:3] + [[]] + basis[4:]          # the same row, added in the table: its own place
    p = text_sld.from_rows("SB", "S", header, rows, "AUTO", added)
    assert p["links"]["3"] == ["F1:C:LAMPSET~3"] and not p["sld"]["swaps"], (p["links"], p["sld"]["swaps"])


if __name__ == "__main__":
    test_edited_row_replaces_its_part_in_place()
    test_edited_surge_arrester_or_bms_row_replaces_its_own_part()
    test_symbol_is_what_the_row_is_not_what_it_is_for()
    test_edited_row_to_a_second_lamp_fuse_draws_a_fuse()
    test_incoming_lamps_follow_qty()
    test_new_row_qty_ignores_a_heading_in_the_qty_column()
    test_excel_control_fuse_by_tag()
    test_excel_lamps_and_their_fuse()
    test_edit_uploaded_sld()
    test_two_bus_flow()
    test_sample_bom()
    test_multi_and_trip_steps()
    test_trip_above_frame_is_error()
    test_check_endpoint_suggests_fix()
    test_small_motor_star_delta_is_fixed()
    test_other_section()
    test_excel_multi_board()
    test_render_set()
    print("all ok")
