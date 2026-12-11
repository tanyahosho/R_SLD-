# Reverse SLD — Phase 1 (Reverse iSLD)

Describe an electrical panel in a prompt, or upload an Excel BOM, and get:

1. a single line diagram at A4 / A3 / A2 / A1 / A0 (picked for the size of the board), as a vector PDF and a JPG, and
2. a rule-based BOM in Excel (by section + consolidated).

No AI key is needed: prompts and Excel files are read by rules on this computer (free, no limit).

**New to the project?** Start with the developer docs in [`docs/`](docs/README.md): overview, architecture,
workflows, tech stack, code structure, data model, API, configuration, roadmap and FAQ.

```
reverse iSLD/
  backend/                 Python 3.14, FastAPI
    app.py                 API: wizard, generate, chat (+ serves frontend/dist if built)
    steps.py               guided wizard state machine (no LLM)
    schema.py              pydantic models + yaml loader
    text_sld.py            prompt / Excel BOM -> SLD by rules (no AI)
    text_edit.py           prompt edits on a generated SLD by rules (no AI)
    llm.py                 optional AI fallback: local Ollama model first, else Gemini
    sld_builder.py         wizard answers -> SLD JSON (no LLM)
    validator.py           engineering errors / warnings
    bom_engine.py          SLD JSON -> BOM lines (rules from yaml)
    renderer.py            SLD JSON -> JPG + PDF (matplotlib)
    exporter.py            BOM -> Excel
    history.py             saved chats (backend/history/*.json)
    config/options.yaml            chips, enums, page sizes, limits
    config/section_templates.yaml  questions, defaults, section widths
    config/bom_rules.yaml          busbar table, factors, accessories, validation limits
    config/components.yaml         every component, the names used for it, how it is drawn (see below)
    registry.py            loads components.yaml; all readers ask it "which component is this text?"
    tests/                 sample SLDs + quick flow checks
  frontend/                React + TypeScript + Vite UI
  docs/                    developer documentation (start at docs/README.md)
```

## First-time setup

```powershell
# backend
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # optional: only for the AI fallbacks (see below)

# frontend
cd ..\frontend
npm install
```

Everything works without any key: prompt and Excel generation, prompt edits, drawing, BOM, Compare, Edit PDF.
`.env` is only for an optional AI fallback, used when the rules cannot read a prompt:

- **Free, no limit (recommended):** install [Ollama](https://ollama.com) (MIT), run `ollama pull qwen2.5:7b`
  (Apache-2.0 model, about 5 GB, needs ~8 GB RAM), and set `OLLAMA_MODEL=qwen2.5:7b`. It runs on this computer.
- `GEMINI_API_KEY` + `GEMINI_MODEL` still work but have a usage limit. Ollama is used first when both are set.

All app text is in English.

## Run (development, two terminals)

```powershell
# terminal 1
cd backend
.venv\Scripts\python -m uvicorn app:app --reload --port 8000

# terminal 2
cd frontend
npm run dev          # open http://localhost:5180
```

## Run (single server)

```powershell
cd frontend; npm run build
cd ..\backend; .venv\Scripts\python -m uvicorn app:app --port 8000   # open http://localhost:8000
```

## Checks

```powershell
cd backend
.venv\Scripts\python -m tests.test_flow
.venv\Scripts\python -m tests.test_registry
```

Generated JPG and Excel files go to `backend/output/`.
Chats are saved to `backend/history/` (one JSON file each) and can be reopened from **History** in the top bar.

## Generate an SLD from a prompt or an Excel BOM (no AI)

**Generate SLD** in the top bar (the step-by-step wizard is no longer shown). Code: `backend/text_sld.py`.

**Prompt.** Write the board item by item, with quantity, rating, poles and type, separated by `;`, commas or new lines:

```
MSB-1 panel. 1600AF/1600AT 4P ACB incomer with CT 1600/5A, DM, EMS, ammeter, voltmeter, surge arrester and IDMTL relays.
Busbar 2000A copper.
6 nos 250A TPN MCCB for lifts with ZCT and ELR; 4 x 100A TPN MCCB for lighting DB; 2 nos 63A MCCB spare;
3 nos 400A TPN MCCB to SMDB with CT, DM and EMS; 2 pumps 15kW star-delta; 1 no 7.5 kW DOL fan. A1 page.
```

- Quantities: `6 nos`, `4 x`, `qty 3`, `two`. Ratings: `250A` or `250AF/200AT`. Poles: `TPN`, `TP`, `DP`, `SPN`, `4P`.
- Types: ACB, MCCB, MCB, RCCB/ELCB, RCBO, HRC fuse / fuse switch, isolator. Motors: `15kW pump star-delta`, `7.5 kW DOL`.
- Accessories after `with` belong to that item: ZCT/ELR, DM/EMS/MFM/kWh, ammeter/voltmeter, IDMTL/OCR/EF relays,
  lamps, surge arrester, CT ratio.
- The item marked incomer / main / I/C is the incomer; if none is marked, the first and biggest breaker is.
  Two incomers or a bus coupler give two busbar sections.
- Page: `A0`..`A4`, or leave it out and it is picked from the number of feeders (A3 up to A0). Long boards wrap into
  rows so the sheet is filled. Also read: project / panel name, drawing no, transformer / DG / LT supply, 230V 1Ph,
  full neutral, aluminium busbar.

The chat shows what was read and anything that is not drawn, so it can be checked.

**Excel BOM.** "Upload Excel BOM" under the prompt box. A `.xlsx` or `.csv` with a **Qty** column (`4 Nos`, `1 Set`, `2`)
and a **Description** / **Inventory Description** column, like the EMSB BOM sheets: each breaker row is followed by its
CTs, meters and relays, which are attached to it; busbar, busduct and enclosure rows set the panel parts. A row with only
a name (no description, no qty) starts a new panel; each sheet is a panel too. A **Board** column (several boards in
one sheet), a separate **Specification** column and a **Feeder / Tag** column are read too, and summary sheets are left
out. Several panels: the first is drawn, a button per panel draws the others, and **Draw all panels in one PDF** puts
every panel into one multi-page PDF (small panels share a sheet) with one BOM Excel.

**Change it by prompt (no AI):** `add 2 nos 63A TPN MCCB for AC with ELR`, `remove F3` / `remove F3-F6`,
`change F2 to 200A`, `make F4 spare`, `F3 load Lift 1`, `add ELR to F1, F2`, `remove all spare feeders`,
`change all 100A MCCB to 125A`, `incomer 2000A ACB`, `busbar 3200A aluminium`, `page A0`. Anything else:
**Edit components**. Code: `backend/text_edit.py`.

## Edit an SLD (no AI)

- **Uploaded drawing:** in **Compare SLDs**, upload a PDF, image or JSON and click **✏️ Edit SLD** next to it.
- **Generated drawing:** click **✏️ Edit components** above the chat box.

The SLD opens as sections in the review list. **✏️ Edit** changes a section's ratings, devices and text,
or deletes it; **➕ Add section** adds a new one. **Generate** makes the updated drawing (same drawing no)
and the chat is saved in **History**. Code: `sld_to_state` in `backend/sld_builder.py`, `POST /api/wizard/from_sld`.

## Edit PDF (prompt edits on an uploaded SLD)

**Edit PDF** in the top bar: upload an SLD PDF (or PNG / JPG), view it like a PDF reader (pages strip,
zoom, fit width / page, drag to move, Ctrl + wheel to zoom), type what to change, check the preview,
apply, and **Download PDF**. Free and open source only: pdf.js (Apache-2.0) shows the file, PyMuPDF
(AGPL-3.0) edits it, RapidOCR (Apache-2.0) reads pages that have no text layer. No AI key needed.

Prompts the rules understand (pdf_commands.py):

- `Replace ammeter with voltmeter`: the letter inside the meter circle changes (A → V), the circle stays
- `Remove the ammeter` / `Delete "SPARE"`: removes the symbol (circle + letter) or the text
- `Change 630A to 800A`, `MCCB -> ACB`: rewrites the label in the same place, size, direction and colour
- `Add a voltmeter next to the ammeter` (or `below the MFM`): draws a new meter in the nearest free spot
- With **Select area**: `Erase the selected area`, `Add text "SPARE"`, or any prompt limited to that box
- `on page 2` limits to one page. Known meters: ammeter, voltmeter, kWh, kW, MFM, PF, Hz, AS, VS, DM,
  EMS, ELR, ZCT, CT (a meter is found as its letter inside a circle or box).

Every prompt first shows the changes on the drawing as revision clouds (red = remove, blue = change,
green = add). Untick any to skip them. Each apply makes a new version: **Undo / Redo**, click any version
to go back, and **Original / Edited** to compare with the upload. If the rules cannot read a prompt and
`GEMINI_API_KEY` is set, the AI only turns it into the same kind of command (optional).

Limits: new text is written in Helvetica (the drawing's own font is usually a subset that cannot be
reused); removing a meter leaves the wire ending where it was; scanned pages are edited by whiting out
pixels; OCR of a page with no text layer takes up to a minute the first time (it starts in the background
on upload). Files are kept in `backend/pdf_edits/` and deleted after 7 days.
Code: `backend/pdf_editor.py`, `backend/pdf_commands.py`, `frontend/src/pdfedit/`.

## Components and their names (config/components.yaml)

Every component the app reads or draws (breakers, meters, relays, CTs, lamps, SPD, ATS) is defined once in
`backend/config/components.yaml`: its id, the words and labels used for it by different consultants, the symbol
it is drawn with, its BOM extras and its Edit PDF symbol. The prompt reader, the Excel reader, the PDF / OCR
drawing reader, prompt edits, Edit PDF, the renderer and the BOM all read this one file through `registry.py`.

- **Another name for a component** (e.g. a consultant writes `SDF` or `EFR`): add it to that component's `words`.
- **A name that means something else on a drawing** (a plain `FUSE` is a meter tap fuse, `63A TPN ISOL` is the
  local isolator at the load): also list it under `skip_in_drawings`.
- **A new component that looks like an existing one** (e.g. an MCCB tap-off unit): copy a block, give it a new id,
  words, `shape` and `label`. It is read, drawn and costed with no code change. A completely new symbol shape still
  needs a drawing function in `renderer.py`.
- **Unknown labels are never guessed.** A rated label that matches nothing (`63A TPN XYZ`) is not drawn, is shown
  in the notes as "Not recognized" / "Not drawn", and is kept in `backend/logs/unrecognized.jsonl`.

After editing the file:

```powershell
cd backend
.venv\Scripts\python registry.py validate                     # checks the file, with a clear message per mistake
.venv\Scripts\python registry.py check "63AF/ 63AT TPN MCCB"  # what a label is read as
.venv\Scripts\python registry.py unrecognized                 # labels nothing matched, most recent first
.venv\Scripts\python -m tests.test_registry
```

Then restart the backend, or call `POST /api/registry/reload` (a file with a mistake is refused and the old one
stays in use). `uvicorn --reload` only watches `.py` files. A mistake in the file also stops the server at
start-up with the same message. `GET /api/registry` lists the components, `GET /api/registry/unrecognized`
the unknown labels.

## Notes

- All numbers (busbar sizes, current density, motor factors, MPCB/OLR ranges, section widths,
  validation limits) are in the yaml files. Change them there, not in code.
- Motor protection: DOL uses an MPCB whose range covers FLC (MCCB if FLC is above the MPCB table);
  Star-Delta uses an MCCB rated at least `star_delta_mccb_factor × FLC` (1.25 by default).
- The BOM is preliminary. Verify it with a design engineer.
