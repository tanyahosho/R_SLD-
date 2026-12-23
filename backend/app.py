"""FastAPI server: wizard, generate (validate -> JPG + BOM + Excel), and LLM chat.

Run:  uvicorn app:app --reload --port 8000
"""
from __future__ import annotations

import base64
import binascii
import logging
import re

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

import autofix
import bom_template
import compare
import history
import llm
import registry
import text_edit
import text_sld
import user_components
import pdf_commands
import pdf_editor
import steps
from bom_engine import bom_counts, build_bom
from exporter import export_bom
from renderer import render, render_set, set_sheets
from schema import SLD, options
from sld_builder import OUTPUT_DIR, build_sld, next_drawing_no, sld_to_state
from other import other_details
from validator import validate

FRONTEND_DIST = Path(__file__).parent.parent / "frontend" / "dist"
log = logging.getLogger("reverse_sld")
MAX_CHARS = options()["limits"]["max_input_chars"]
registry.get()  # a mistake in config/components.yaml stops the server here with a clear message

app = FastAPI(title="SLD")
OUTPUT_DIR.mkdir(exist_ok=True)
app.mount("/files", StaticFiles(directory=OUTPUT_DIR), name="files")


def _friendly(err: ValidationError) -> str:
    """Short plain-English summary of pydantic errors."""
    parts = []
    for e in err.errors()[:4]:
        loc = ".".join(str(x) for x in e["loc"])
        msg = e["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "The panel data has a problem: " + "; ".join(parts)


# ------------------------------------------------------------------ models

class AnswerIn(BaseModel):
    state: dict[str, Any]
    step_id: str
    value: Any = None


class TextIn(BaseModel):
    state: dict[str, Any]
    step_id: str
    text: str


class StateIn(BaseModel):
    state: dict[str, Any]


class SldIn(BaseModel):
    sld: dict[str, Any]


class ChatIn(BaseModel):
    message: str
    sld: dict[str, Any] | None = None


# ------------------------------------------------------------------ wizard

@app.get("/api/config")
def config() -> dict[str, Any]:
    return steps.section_choices()


@app.post("/api/wizard/start")
def wizard_start() -> dict[str, Any]:
    st = steps.new_state()
    return {"state": st, "step": steps.next_step(st)}


@app.post("/api/wizard/answer")
def wizard_answer(body: AnswerIn) -> dict[str, Any]:
    try:
        st = steps.apply_answer(body.state, body.step_id, body.value)
    except steps.AnswerError as e:
        raise HTTPException(400, str(e)) from None
    except (KeyError, TypeError):
        raise HTTPException(400, "The wizard state is invalid. Click 'New drawing' to start again.") from None
    return {"state": st, "step": steps.next_step(st)}


@app.post("/api/wizard/text")
def wizard_text(body: TextIn) -> dict[str, Any]:
    """Typed answer: cheap local parse first, LLM only for that one field if needed."""
    text = body.text.strip()[:MAX_CHARS]
    step = steps.next_step(body.state)
    if step["id"] != body.step_id:
        raise HTTPException(400, "This question is no longer active.")
    value = steps.normalize_local(step, text)
    if value is None:
        try:
            value = llm.normalize_field(step["question"], step["input"], steps.allowed_for(step), text)
        except llm.LLMUnavailable as e:
            raise HTTPException(400, f"Could not read '{text}'. Pick a chip or type a number. ({e})") from None
    if value is None:
        raise HTTPException(400, f"Could not read '{text}'. Pick a chip or type it more clearly.")
    try:
        st = steps.apply_answer(body.state, body.step_id, value)
    except steps.AnswerError as e:
        raise HTTPException(400, str(e)) from None
    return {"state": st, "step": steps.next_step(st), "value": value}


@app.post("/api/wizard/step")
def wizard_step(body: StateIn) -> dict[str, Any]:
    """Next step for a state edited on the client (review edits, 'add another section')."""
    try:
        return {"state": body.state, "step": steps.next_step(body.state)}
    except (KeyError, TypeError):
        raise HTTPException(400, "The wizard state is invalid. Click 'New drawing' to start again.") from None


@app.post("/api/wizard/from_sld")
def wizard_from_sld(body: SldIn) -> dict[str, Any]:
    """Open an SLD (uploaded or already generated) as editable sections at review, without AI."""
    try:
        st = sld_to_state(SLD.model_validate(body.sld))
    except ValidationError as e:
        raise HTTPException(400, _friendly(e)) from None
    return {"state": st, "step": steps.next_step(st)}


@app.post("/api/wizard/build")
def wizard_build(body: StateIn) -> dict[str, Any]:
    try:
        sld = build_sld(body.state)
    except ValidationError as e:
        raise HTTPException(400, _friendly(e)) from None
    except KeyError:
        raise HTTPException(400, "Some required answers are missing. Finish the wizard first.") from None
    return {"sld": sld.model_dump()}


@app.post("/api/wizard/check")
def wizard_check(body: StateIn) -> dict[str, Any]:
    """Validate the finished wizard BEFORE Generate: errors, warnings and a suggested fix."""
    try:
        sld = build_sld(body.state)
    except ValidationError as e:
        return {"errors": [_friendly(e)], "warnings": [], "suggestion": None}
    except KeyError:
        return {"errors": ["Some required answers are missing. Finish the wizard first."], "warnings": [],
                "suggestion": None}
    check = validate(sld)
    return {"errors": check.errors, "warnings": check.warnings,
            "suggestion": autofix.suggest(sld) if check.errors or check.warnings else None}


# ------------------------------------------------------------------ generate

def _generate(sld: SLD) -> dict[str, Any]:
    """Validate, then render JPG + BOM + Excel. Errors block generation."""
    try:
        return _generate_inner(sld)
    except Exception as exc:  # never a bare 500: the user sees what failed
        log.exception("generate failed")
        return {"ok": False, "errors": [f"The drawing could not be made: {exc}"], "warnings": [],
                "sld": sld.model_dump(), "suggestion": None}


def _generate_inner(sld: SLD) -> dict[str, Any]:
    check = validate(sld)
    if not check.ok:
        return {"ok": False, "errors": check.errors, "warnings": check.warnings, "sld": sld.model_dump(),
                "suggestion": autofix.suggest(sld)}
    stem = f"{sld.project.drawing_no or 'drawing'}_{datetime.now():%H%M%S%f}"
    regions: dict[str, list[float]] = {}
    jpg = render(sld, OUTPUT_DIR / f"{stem}.jpg", regions)
    lines = build_bom(sld)
    xlsx = export_bom(sld, lines, OUTPUT_DIR / f"{stem}_BOM.xlsx")
    return {
        "ok": True, "errors": [], "warnings": check.warnings, "sld": sld.model_dump(),
        "image_url": f"/files/{jpg.name}", "excel_url": f"/files/{xlsx.name}",
        "pdf_url": f"/files/{jpg.with_suffix('.pdf').name}",
        "bom": [ln.to_dict() for ln in lines], "counts": bom_counts(sld, lines), "other": other_details(sld),
        "regions": regions,
    }


@app.post("/api/generate")
def generate(body: SldIn) -> dict[str, Any]:
    try:
        sld = SLD.model_validate(body.sld)
    except ValidationError as e:
        raise HTTPException(400, _friendly(e)) from None
    return _generate(sld)


# ------------------------------------------------------------------ chat / quick mode

NEW_PANEL_RE = re.compile(r"\b(?:new|create|make|generate|draw|design|prepare)\b.*\b(?:panel|sld|board|drawing|diagram)\b|"
                          r"\bincom\w*\b.*\b(?:mccb|mcb|feeders?)\b", re.I | re.S)


def _rules_reply(text: str, read_as: list[str], notes: list[str]) -> dict[str, Any]:
    return {"text": text, "list": read_as + [f"Note: {n}" for n in notes]}


@app.post("/api/chat")
def chat(body: ChatIn) -> dict[str, Any]:
    """Prompt -> new SLD, or prompt -> change to the current SLD. Rules first (free, no AI, no limit);
    AI only if the rules cannot read it AND a local model / key is set up."""
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "Type a message first.")
    if len(msg) > MAX_CHARS:
        raise HTTPException(400, f"Keep the message under {MAX_CHARS} characters.")
    current = None
    if body.sld:
        try:
            current = SLD.model_validate(body.sld)
        except (ValidationError, ValueError):
            current = None

    rule_error = ""
    if current is None or NEW_PANEL_RE.search(msg):
        try:
            built = text_sld.from_prompt(msg)
            result = _generate(built.sld)
            return {"intent": "create", "reply": "", "result": result,
                    "read": _rules_reply("Read from your description:", built.read_as, built.notes)}
        except text_sld.TextSldError as e:
            rule_error = str(e)
            if current is None and not llm.available():
                return {"intent": "clarify", "reply": rule_error, "result": None}
    if current is not None and not rule_error:
        try:
            new, reply = text_edit.edit(current, msg)
            new.project.drawing_no = current.project.drawing_no
            return {"intent": "edit", "reply": reply, "result": _generate(new)}
        except text_sld.TextSldError as e:
            rule_error = str(e)
            if not llm.available():
                return {"intent": "clarify", "reply": rule_error, "result": None}

    # optional AI fallback (local Ollama model, or Gemini if a key is still set)
    counts = None
    if current is not None:
        try:
            counts = bom_counts(current, build_bom(current))
        except ValueError:
            counts = None
    try:
        out = llm.chat(msg, current, counts)
    except llm.LLMUnavailable as e:
        return {"intent": "clarify", "reply": rule_error or str(e), "result": None}
    sld: SLD | None = out["sld"]
    result = None
    if sld is not None:
        if current is not None and out["intent"] == "edit":
            sld.project.drawing_no = current.project.drawing_no
        else:
            sld.project.drawing_no = next_drawing_no()
            sld.project.date = datetime.now().date().isoformat()
        result = _generate(sld)
    return {"intent": out["intent"], "reply": out["reply"], "result": result}


@app.get("/api/template/bom.xlsx")
def bom_template_file() -> Response:
    """The blank BOM workbook (Board / Section / Item / Specification / Qty / ...) to fill and upload."""
    return Response(bom_template.build(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="SLD_BOM_Template.xlsx"'})


class ExcelIn(BaseModel):
    name: str
    data: str  # base64 file content
    page: str = "AUTO"


@app.post("/api/generate/excel")
def generate_excel(body: ExcelIn) -> dict[str, Any]:
    """Excel / CSV BOM (Qty + Description) -> one SLD per panel in the file; the first one is drawn."""
    try:
        raw = base64.b64decode(body.data, validate=False)
    except (ValueError, binascii.Error):
        raise HTTPException(400, "The file could not be read. Upload it again.") from None
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(400, "The Excel file is larger than 20 MB.")
    try:
        panels = text_sld.from_excel(raw, body.name, body.page or "AUTO")
    except text_sld.TextSldError as e:
        raise HTTPException(400, f"{body.name}: {e}") from None
    first = next((p for p in panels if p["sld"]), None)
    result = _generate(SLD.model_validate(first["sld"])) if first else None
    return {"panels": panels, "result": result, "drawn": first["name"] if first else None}


class RowsIn(BaseModel):
    panel: str
    sheet: str = ""
    header: list[str] = []
    rows: list[list[str]]
    page: str = "AUTO"
    basis: list[list[str] | None] | None = None   # each row's cells as last read as a part (None: a new row)


@app.post("/api/generate/excel_rows")
def generate_excel_rows(body: RowsIn) -> dict[str, Any]:
    """The Excel rows of one panel, edited beside its drawing -> that panel again, drawn."""
    if len(body.rows) > text_sld.SOURCE_MAX_ROWS:
        raise HTTPException(400, f"A panel can have up to {text_sld.SOURCE_MAX_ROWS} rows.")
    panel = text_sld.from_rows(body.panel, body.sheet, body.header, body.rows, body.page or "AUTO", body.basis)
    result = _generate(SLD.model_validate(panel["sld"])) if panel["sld"] else None
    return {"panel": panel, "result": result}


class ExcelEditIn(RowsIn):
    message: str
    marks: list[str] = []
    links: dict[str, list[str]] = {}


@app.post("/api/excel/edit")
def excel_edit_rows(body: ExcelEditIn) -> dict[str, Any]:
    """A chat edit on a drawing made from an Excel BOM: made in its rows (they stay the source), then the
    panel is read again from them and drawn. Changed / added rows come back marked to highlight them."""
    import excel_edit
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "Type a message first.")
    if len(msg) > MAX_CHARS:
        raise HTTPException(400, f"Keep the message under {MAX_CHARS} characters.")
    try:
        rows, marks, reply, page = excel_edit.edit_rows(body.header, body.rows, body.marks, body.links, msg)
    except text_sld.TextSldError as e:
        return {"reply": str(e), "panel": None, "result": None, "page": ""}
    panel = text_sld.from_rows(body.panel, body.sheet, body.header, rows, page or body.page or "AUTO")
    if panel.get("source"):
        panel["source"]["marks"] = marks
    result = _generate(SLD.model_validate(panel["sld"])) if panel["sld"] else None
    if panel["error"]:
        reply = f"{reply} But the panel could not be read from the rows: {panel['error']}"
    return {"reply": reply, "panel": panel, "result": result, "page": page}


class SetIn(BaseModel):
    slds: list[dict[str, Any]]
    page: str = "AUTO"
    name: str = ""
    drawing_no: str = ""   # the same set drawn again (e.g. an older one, to add its highlight regions): keep its number


SET_MAX = 200          # panels in one set
SET_AUTO_PAGES = ["A3", "A2", "A1"]  # "Auto": the smallest of these that holds every board readably,
SET_MULTI_PAGE = "A1"                  # else A1 sheets, as many as needed (text never shrunk to fit)


@app.post("/api/generate/set")
def generate_set(body: SetIn) -> dict[str, Any]:
    """Several panels (every panel of an Excel BOM) -> one PDF. Page "AUTO": the smallest sheet (A3 / A2 / A1)
    that holds every board at a readable size, else as many A1 sheets as needed. A chosen page size: small panels side by side on a sheet, more sheets
    when one is full. Panels with errors are left out and listed. Also one BOM Excel for the whole set
    (by panel and section, and consolidated)."""
    if not body.slds:
        raise HTTPException(400, "There are no panels to draw.")
    if len(body.slds) > SET_MAX:
        raise HTTPException(400, f"Draw up to {SET_MAX} panels at a time.")
    good: list[SLD] = []
    skipped: list[dict[str, Any]] = []
    for i, raw in enumerate(body.slds):
        name = str((raw.get("project") or {}).get("name") or f"Panel {i + 1}")
        try:
            sld = SLD.model_validate(raw)
        except ValidationError as e:
            skipped.append({"name": name, "errors": [_friendly(e)]})
            continue
        check = validate(sld)
        if not check.ok:
            skipped.append({"name": name, "errors": check.errors})
            continue
        good.append(sld)
    if not good:
        return {"ok": False, "skipped": skipped, "errors": ["None of the panels can be drawn. Fix them one by one first."]}
    sizes = [str(p["value"] if isinstance(p, dict) else p) for p in options()["page_sizes"]]
    if body.page in sizes:
        size = body.page
    else:   # Auto: readable text, one more sheet when a sheet is full
        size = next((s for s in SET_AUTO_PAGES if s in sizes and set_sheets(good, s) == 1), SET_MULTI_PAGE)
    drawing_no = re.sub(r"[^\w.\-]", "", body.drawing_no)[:40] or next_drawing_no()
    title = (body.name or "Panels").strip()[:60]
    stem = OUTPUT_DIR / f"{drawing_no}_SET_{datetime.now():%H%M%S%f}"
    try:
        sheet_regions: list[dict[str, dict[str, list[float]]]] = []
        pdf, jpgs, sheets = render_set(good, stem.with_suffix(".jpg"), size, "landscape", title, drawing_no,
                                       one_sheet=False, regions=sheet_regions)
        lines = []
        for sld in good:
            # one Excel for the set: each section is named with its panel, so groups stay apart
            pname = sld.project.name
            lines += [replace(ln, section_id=f"{pname} / {ln.section_id}", section_name=f"{pname} - {ln.section_name}")
                      for ln in build_bom(sld)]
        head = good[0].model_copy(update={"project": good[0].project.model_copy(
            update={"name": title, "drawing_no": drawing_no})})
        xlsx = export_bom(head, lines, OUTPUT_DIR / f"{stem.name}_BOM.xlsx")
    except Exception as exc:  # never a bare 500
        log.exception("generate set failed")
        return {"ok": False, "skipped": skipped, "errors": [f"The drawings could not be made: {exc}"]}
    return {"ok": True, "errors": [], "skipped": skipped, "drawing_no": drawing_no, "page": size,
            "pdf_url": f"/files/{pdf.name}", "excel_url": f"/files/{xlsx.name}",
            # regions: where each panel's parts are on the sheet, to highlight an Excel row's part there
            "sheets": [{"image_url": f"/files/{j.name}", "thumb_url": f"/files/{j.stem}_s.jpg", "panels": names,
                        "regions": reg} for j, names, reg in zip(jpgs, sheets, sheet_regions)]}


# ------------------------------------------------------------------ compare SLDs

class UploadIn(BaseModel):
    name: str
    mime: str = ""
    data: str  # base64 file content


class CompareItem(BaseModel):
    name: str
    source: str = "json"
    sld: dict[str, Any] | None = None
    bom: list[dict[str, Any]] | None = None   # an uploaded BOM sheet (source "bom"): its rows as read
    sld_index: int = 0  # which uploaded SLD (file) this panel belongs to


class CompareIn(BaseModel):
    items: list[CompareItem]


class CompareChatIn(CompareIn):
    message: str
    past: list[dict[str, str]] = []


def _analyse_all(items: list[CompareItem]) -> list[dict[str, Any]]:
    if len(items) > compare.MAX_PANELS:
        raise HTTPException(400, f"Compare up to {compare.MAX_PANELS} panels at a time.")
    if len({it.sld_index for it in items}) > compare.MAX_FILES:
        raise HTTPException(400, f"Compare up to {compare.MAX_FILES} SLDs at a time.")
    out = []
    for it in items:
        if it.source == "bom":
            out.append({**compare.analyse_bom(it.name, it.bom or []), "sld_index": it.sld_index})
            continue
        if it.sld is None:
            raise HTTPException(400, f"File {it.sld_index + 1} ({it.name}): it has no SLD.")
        try:
            out.append({**compare.analyse(it.name, SLD.model_validate(it.sld), it.source), "sld_index": it.sld_index})
        except ValidationError as e:
            raise HTTPException(400, f"SLD {it.sld_index + 1} ({it.name}): {_friendly(e)}") from None
    return out


@app.post("/api/compare/read")
def compare_read(body: UploadIn) -> dict[str, Any]:
    """Read one uploaded file (JSON, image or PDF) and work out the BOM of each panel in it.
    A BOM sheet (Excel / CSV) is read as it is."""
    if compare.is_bom(body.name):
        try:
            rows, notes = compare.read_bom(body.name, body.data)
        except compare.CompareError as e:
            raise HTTPException(400, f"{body.name}: {e}") from None
        return {"items": [{**compare.analyse_bom(body.name, rows, notes), "region": None}]}
    try:
        panels = compare.read_sld(body.name, body.mime, body.data)
    except compare.CompareError as e:
        raise HTTPException(400, f"{body.name}: {e}") from None
    try:
        return {"items": [{**compare.analyse(name, sld, source, notes), "region": region}
                          for name, sld, source, notes, region in panels]}
    except Exception as exc:  # BOM rules failed on an odd drawing
        log.exception("compare analyse failed")
        raise HTTPException(400, f"{body.name}: the BOM could not be worked out ({exc}).") from None


@app.post("/api/compare")
def compare_run(body: CompareIn) -> dict[str, Any]:
    if len({it.sld_index for it in body.items}) < 2:
        raise HTTPException(400, "Upload at least 2 files (SLD or BOM) to compare.")
    items = _analyse_all(body.items)
    return {"items": items, "table": compare.compare(items)}


@app.post("/api/compare/chat")
def compare_chat(body: CompareChatIn) -> dict[str, Any]:
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "Type a message first.")
    if len(msg) > MAX_CHARS:
        raise HTTPException(400, f"Keep the message under {MAX_CHARS} characters.")
    if len({it.sld_index for it in body.items}) < 2:
        raise HTTPException(400, "Upload at least 2 files (SLD or BOM) to compare first.")
    items = _analyse_all(body.items)
    context = compare.chat_context(items, compare.compare(items))
    try:
        return {"reply": llm.compare_chat(msg, context, body.past), "tone": None}
    except llm.LLMUnavailable as e:
        return {"reply": str(e), "tone": "error"}


# ------------------------------------------------------------------ saved chats

class ChatSaveIn(BaseModel):
    title: str = ""
    mode: str = "guided"
    data: dict[str, Any]


@app.get("/api/history")
def history_list() -> list[dict[str, Any]]:
    return history.list_all()


@app.get("/api/history/{chat_id}")
def history_get(chat_id: str) -> dict[str, Any]:
    try:
        data = history.load(chat_id)
    except history.HistoryError as e:
        raise HTTPException(400, str(e)) from None
    if data is None:
        raise HTTPException(404, "This chat was not found. It may have been deleted.")
    return data


@app.put("/api/history/{chat_id}")
def history_put(chat_id: str, body: ChatSaveIn) -> dict[str, Any]:
    try:
        return history.save(chat_id, {"title": body.title, "mode": body.mode, **body.data})
    except history.HistoryError as e:
        raise HTTPException(400, str(e)) from None


@app.delete("/api/history/{chat_id}")
def history_delete(chat_id: str) -> dict[str, bool]:
    try:
        return {"deleted": history.delete(chat_id)}
    except history.HistoryError as e:
        raise HTTPException(400, str(e)) from None


# ------------------------------------------------------------------ edit an uploaded PDF

class PdfOpenIn(BaseModel):
    name: str
    data: str  # base64 file content


class PdfPlanIn(BaseModel):
    prompt: str
    selection: dict[str, Any] | None = None  # {"page": 1-based, "box": [x0, y0, x1, y1] as 0..1 of the page}
    page: int | None = None                  # page in view (for messages only)


class PdfApplyIn(BaseModel):
    plan_id: str
    ids: list[str]
    prompt: str = ""
    moves: dict[str, list[float]] = {}   # change id -> [dx, dy]: its cloud was dragged (page fractions)


class PdfGotoIn(BaseModel):
    version: int


def _pdf_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except pdf_editor.EditError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/pdf/open")
def pdf_open(body: PdfOpenIn) -> dict[str, Any]:
    try:
        raw = base64.b64decode(body.data, validate=False)
    except (ValueError, binascii.Error):
        raise HTTPException(400, "The file could not be read. Upload it again.") from None
    return _pdf_call(pdf_editor.open_file, body.name, raw)


@app.get("/api/pdf/symbols")
def pdf_symbols() -> list[dict[str, Any]]:
    return pdf_commands.symbol_list()


# ------------------------------------------------------------------ component registry (config/components.yaml)

@app.get("/api/registry")
def registry_list() -> list[dict[str, Any]]:
    """Every component, its words and its symbol, as loaded from config/components.yaml."""
    return registry.summary()


@app.get("/api/registry/unrecognized")
def registry_unrecognized() -> list[dict[str, Any]]:
    """Labels from prompts / drawings that no component matched (newest first), to add to the yaml."""
    return registry.unrecognized()


@app.post("/api/registry/reload")
def registry_reload() -> dict[str, Any]:
    """Load config/components.yaml again after editing it. A wrong file is refused and the old one stays."""
    try:
        reg = registry.reload()
    except registry.RegistryError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True, "components": len(reg.components)}


# ------------------------------------------------------------------ components the user adds (no code change)

class UserComponentIn(BaseModel):
    name: str
    label: str = ""
    words: list[str] | str = []
    description: str = ""
    rating: str = ""
    placement: str
    category: str = "accessory"
    rating_style: str = "amp"
    bom_items: list[dict[str, Any]] = []
    image: str | None = None          # base64 PNG / JPG of the symbol (data: URL prefix allowed)


class ImageIn(BaseModel):
    image: str


def _image_bytes(b64: str | None) -> bytes | None:
    if not b64:
        return None
    try:
        return base64.b64decode(b64.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "The picture could not be read. Upload it again.") from None


def _user_call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except user_components.UserComponentError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/user-components")
def user_component_list() -> list[dict[str, Any]]:
    return user_components.listing()


@app.post("/api/user-components/trace")
def user_component_trace(body: ImageIn) -> dict[str, Any]:
    """Picture of a symbol -> its outline, for the preview (nothing is saved)."""
    return _user_call(user_components.trace, _image_bytes(body.image) or b"")


@app.post("/api/user-components")
def user_component_add(body: UserComponentIn) -> dict[str, Any]:
    return _user_call(user_components.save, body.model_dump(exclude={"image"}), _image_bytes(body.image))


@app.put("/api/user-components/{cid}")
def user_component_update(cid: str, body: UserComponentIn) -> dict[str, Any]:
    return _user_call(user_components.save, body.model_dump(exclude={"image"}), _image_bytes(body.image), cid)


@app.delete("/api/user-components/{cid}")
def user_component_delete(cid: str) -> dict[str, Any]:
    _user_call(user_components.remove, cid)
    return {"deleted": True}


@app.get("/api/pdf/{doc_id}")
def pdf_info(doc_id: str) -> dict[str, Any]:
    return _pdf_call(pdf_editor.info, doc_id)


@app.get("/api/pdf/{doc_id}/file")
def pdf_file(doc_id: str, v: int | None = None) -> FileResponse:
    path = _pdf_call(pdf_editor.pdf_path, doc_id, v)
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/pdf/{doc_id}/download")
def pdf_download(doc_id: str) -> FileResponse:
    info = _pdf_call(pdf_editor.info, doc_id)
    stem = Path(info["name"]).stem or "drawing"
    suffix = "" if info["current"] == 0 else "_edited"
    return FileResponse(_pdf_call(pdf_editor.pdf_path, doc_id), media_type="application/pdf",
                        filename=f"{stem}{suffix}.pdf")


@app.post("/api/pdf/{doc_id}/plan")
def pdf_plan(doc_id: str, body: PdfPlanIn) -> dict[str, Any]:
    """Prompt -> preview of the changes (nothing is written yet)."""
    prompt = body.prompt.strip()[:MAX_CHARS]
    has_sel = bool(body.selection and body.selection.get("box"))
    try:
        cmd = pdf_commands.parse(prompt, has_sel)
    except pdf_commands.CommandError as rule_err:
        # The rules could not read it: ask the AI (free Gemini key) to turn it into the same command
        try:
            out = llm.pdf_command(prompt, pdf_commands.symbol_list(), has_sel)
        except llm.LLMUnavailable:
            raise HTTPException(400, str(rule_err)) from None
        if out.get("action") in (None, "none"):
            raise HTTPException(400, str(rule_err)) from None
        try:
            cmd = pdf_commands.from_dict(out)
        except pdf_commands.CommandError as e:
            raise HTTPException(400, str(e)) from None
        cmd.in_selection = has_sel
    return _pdf_call(pdf_editor.plan, doc_id, cmd, body.selection if has_sel else None, body.page)


@app.post("/api/pdf/{doc_id}/apply")
def pdf_apply(doc_id: str, body: PdfApplyIn) -> dict[str, Any]:
    return _pdf_call(pdf_editor.apply, doc_id, body.plan_id, body.ids, body.prompt, body.moves)


@app.post("/api/pdf/{doc_id}/undo")
def pdf_undo(doc_id: str) -> dict[str, Any]:
    return _pdf_call(pdf_editor.step, doc_id, -1)


@app.post("/api/pdf/{doc_id}/redo")
def pdf_redo(doc_id: str) -> dict[str, Any]:
    return _pdf_call(pdf_editor.step, doc_id, 1)


@app.post("/api/pdf/{doc_id}/goto")
def pdf_goto(doc_id: str, body: PdfGotoIn) -> dict[str, Any]:
    return _pdf_call(pdf_editor.goto, doc_id, body.version)


# ------------------------------------------------------------------ built frontend (optional)

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str) -> FileResponse:
        target = FRONTEND_DIST / path
        return FileResponse(target if path and target.is_file() else FRONTEND_DIST / "index.html")
