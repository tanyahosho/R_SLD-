# Component Registry: How R_iSLD Recognizes Components

A plain-language guide for anyone working on Reverse iSLD. It covers how the app recognizes components, which
file does what, how to add or change a component, what happens with unknown symbols, and whether the system is
ready for production.

---

## 1. The idea

The app reads text: prompts, Excel BOMs, PDF drawings and scanned drawings. It has to answer one question again
and again: **which component does this text describe?**

Examples:

| Text found | Component |
|---|---|
| `250AF/ 200AT TPN MCCB` | MCCB |
| `25A ELCB` | RCCB (ELCB is another name for it) |
| `100A SFU` | Fuse switch |
| `WITH CORE BALANCE CT` | ZCT |
| `63A TPN XYZ` | Unknown. Not drawn, reported to the user |

**Before:** every part of the code kept its own list of names. Five files each had their own list, and the
lists did not match each other.

**Now:** there is **one list, in one file**: `backend/config/components.yaml`. Every part of the app asks the
same helper, `backend/registry.py`.

> **No AI model and no training.** Recognition is rule-based: names and patterns written by people, taken from
> real consultant drawings. It is free, fast and gives the same result every time. To teach it something new,
> add a line to the YAML file. There is nothing to retrain.

---

## 2. Key terms

| Term | Meaning |
|---|---|
| **YAML** | A simple text format for settings. Easy to read and edit, no programming needed. |
| **Component** | One device type: MCCB, ACB, ammeter, ELR, CT, and so on. |
| **Word** | A name people use for a component (`ELCB`, `RESIDUAL CURRENT`). Matched as a whole word, any case, plural "S" allowed. |
| **Pattern (regex)** | A flexible text rule for labels plain words cannot cover. Example: `\b0\s*-\s*\d+\s*V\b` matches `0-500V`, `0 - 440 V`. |
| **Kind** | For accessories: what the app treats it as (`meter`, `elr`, `relay`, `lamp`, ...). |
| **Shape** | The symbol drawn for a breaker: `acb` (X), `bump` (half circle), `rcd` (bump + tail), `isolator` (blade), `fuse_switch`. |
| **Registry** | `registry.py`: loads the YAML, checks it, and answers "what is this text?" |

---

## 3. File map: which file does what

### Files you edit (configuration, no code)

| File | What it holds | When you edit it |
|---|---|---|
| `backend/config/components.yaml` | **Every component**: its names, symbol shape, label style, BOM extras, Edit PDF symbol | New name, new component, consultant variation |
| `backend/config/options.yaml` | UI chips and allowed values (`feeder_types`, `incomer_breakers`, ...) | A new breaker type should appear in the UI |
| `backend/config/bom_rules.yaml` | BOM numbers: busbar table, accessories, extras (what ELR / METERING / PROTECTION add) | BOM quantities or specs change |
| `backend/config/section_templates.yaml` | Wizard questions, section widths | Panel layout rules change |
| `backend/config/symbol_legend.yaml` | **Documentation only**: the consultant legend the drawing style is based on. Code does not read it. | Reference only |

### Code files (what each one does with the registry)

| File | Job | Registry function it calls |
|---|---|---|
| `backend/registry.py` | Loads and checks `components.yaml`, matches text, logs unknown labels | — |
| `backend/text_sld.py` | Prompt / Excel → SLD | `breaker_type()`, `has_kind()` |
| `backend/pdf_reader.py` | PDF text (and OCR words) → SLD | `breaker_type(drawing=True)`, `drawing_tag()`, `find()`, `log_unrecognized()` |
| `backend/ocr_reader.py` | Scanned page → words (then `pdf_reader` reads them) | (through `pdf_reader`) |
| `backend/text_edit.py` | "add ELR to F1" style edits | `feeder_extras_in()`, `has_kind()` |
| `backend/pdf_commands.py` | Edit PDF prompts ("replace ammeter with voltmeter") | `symbols()` |
| `backend/pdf_editor.py` | Finds meter circles on a PDF | `SYMBOLS` (from `pdf_commands`) |
| `backend/renderer.py` | SLD → drawing (JPG/PDF) | `shape()`, `drawing_label()`, `rating_style()` |
| `backend/schema.py` | Data models; pole labels (TPN / 4P) | `pole_style()` |
| `backend/bom_engine.py` | SLD → BOM | `rating_style()`, `bom_flag()` |
| `backend/app.py` | API server; checks the YAML at start-up | `get()`, `reload()`, `summary()`, `unrecognized()` |
| `backend/tests/test_registry.py` | Tests for all of the above | — |

### Generated files

| File | What it is |
|---|---|
| `backend/logs/unrecognized.jsonl` | Labels nothing matched. Review it to find names to add. Rotates at 2 MB. |

---

## 4. How a request flows through the app

```
                         ┌───────────────────────────────┐
  Server starts ───────▶ │ registry.get()                │
                         │  reads components.yaml        │
                         │  checks it (stops if wrong)   │
                         └──────────────┬────────────────┘
                                        │ (kept in memory)
     ┌───────────────┬──────────────────┼──────────────────┬──────────────────┐
     ▼               ▼                  ▼                  ▼                  ▼
 Prompt/Excel    PDF / Scan         Edit prompt         Edit PDF          (drawing + BOM)
 text_sld.py     pdf_reader.py      text_edit.py        pdf_commands.py   renderer.py
                 (+ ocr_reader)                                           bom_engine.py
     │               │                  │                  │                  │
     ▼               ▼                  ▼                  ▼                  ▼
 breaker_type()  breaker_type(       feeder_extras_in()  symbols()         shape()
 has_kind()        drawing=True)                                           drawing_label()
                 drawing_tag()                                             rating_style()
                 find() → unknown?                                         bom_flag()
     │               │
     └──────┬────────┘
            ▼
   Known  → becomes part of the SLD → drawn → costed in the BOM
   Unknown → NOT drawn, NOT in BOM → shown as "Not recognized" / "Not drawn"
             → saved to logs/unrecognized.jsonl
```

### Main registry functions

| Function | Input → Output | Example |
|---|---|---|
| `registry.breaker_type(text, drawing=False)` | text → breaker id or `""` | `"25A ELCB"` → `"RCCB"` |
| `registry.has_kind(text, kind)` | text, kind → True/False | `("CBCT", "zct")` → `True` |
| `registry.find(text)` | text → list of matching component ids | `"63A TPN XYZ"` → `[]` |
| `registry.get().drawing_tag(text, tag)` | drawing label → which extra it gives | `("ELR", "ELR")` → `True` |
| `registry.shape(type)` | breaker type → symbol | `"ACB"` → `"acb"` |
| `registry.drawing_label(type)` | breaker type → text on drawing | `"FUSE_SWITCH"` → `"HRC FUSE"` |
| `registry.rating_style(type)` | → `af_at` / `amp` / `rcd` | `"MCCB"` → `"af_at"` |
| `registry.bom_flag(type, flag)` | → True/False | `("MCCB", "handle")` → `True` |
| `registry.log_unrecognized(source, text)` | saves an unknown label | — |
| `registry.reload()` | reads the YAML again, keeps the old one if the new file is wrong | — |

`drawing=True` means "reading a drawing". It leaves out words listed under `skip_in_drawings` (see section 7).

---

## 5. How drawings are read, made and compared (technical pipeline)

All tools are free and open source and run on this computer. No AI is used unless someone turns on the optional
fallback.

### 5.1 Tools used

| Tool | License | Used for | Where |
|---|---|---|---|
| **pdfplumber** (on pdfminer) | MIT | Reads the real text of a CAD PDF, with the position of every character | `pdf_reader.py` |
| **pypdfium2** | Apache-2.0 / BSD | Turns a PDF page into an image, so OCR can read it | `ocr_reader.py` |
| **RapidOCR** (ONNX Runtime) | Apache-2.0 | OCR: reads text from images and scanned PDFs | `ocr_reader.py`, `pdf_editor.py` |
| **Pillow** + **NumPy** | MIT-style / BSD | Image loading, resizing, cutting into tiles | `ocr_reader.py` |
| **matplotlib** | PSF-style | Draws the SLD (lines, arcs, circles, text) and saves it as JPG + vector PDF | `renderer.py` |
| **PyMuPDF** | AGPL-3.0 | Edit PDF: finds text and drawn shapes, erases, writes new text | `pdf_editor.py` |
| **openpyxl**, **pandas** | MIT / BSD | Reads Excel BOMs; writes the BOM Excel file | `text_sld.py`, `exporter.py` |
| **pydantic** | MIT | Checks that every SLD is valid data (the SLD JSON model) | `schema.py` |
| **PyYAML** | MIT | Reads the config files | `schema.py`, `registry.py` |
| **FastAPI** + uvicorn | MIT / BSD | The backend API | `app.py` |
| **pdf.js** (pdfjs-dist) | Apache-2.0 | Shows PDFs in the browser (Edit PDF viewer, panel crops in Compare) | `frontend/src/` |
| **React** + Vite + TypeScript | MIT / Apache-2.0 | The web UI | `frontend/` |
| Ollama (local) / Gemini | optional | AI fallback only, off by default for drawings | `llm.py` |

> `schemdraw` is in `requirements.txt` but the code does not use it. The drawing is pure matplotlib.

### 5.2 Reading a CAD PDF (PDF with real text)

The app reads the **text labels** on the drawing, not the shapes of the symbols.

```
PDF bytes
  │ pdfplumber: every character + its x/y position and size        (pdf_reader.read)
  ▼
Characters → words                                                  (_words)
  CAD exports often write each letter separately and in any order, so letters on the same
  row are sorted by x and joined while they touch. "6","3","A","F","/" → "63AF/"
  ▼
Words → lines                                                       (_lines)
  Words on the same row and close together form a line. A far gap = another feeder column.
  ▼
Lines → labels                                                      (_labels)
  Lines stacked under each other, left-aligned = one CAD text block:
  "63AF/" + "63AT" + "TPN" + "MCCB"  →  "63AF/ 63AT TPN MCCB"
  ▼
Labels → panels                                                     (_split_panels)
  Each "I.C = 36kA  C.L = 308kW  M.D = 150kW" line marks one panel; its name is the text before it.
  Pages with no breakers (legend, notes) are dropped.
  ▼
Each panel → SLD                                                    (_build)
  • Breaker = label with a breaker name (registry.breaker_type) AND a rating (AF / AT / A).
    Legend tables have names but no ratings, so they are not counted.
  • Motor = label with kW (not "C.L = ...kW" panel loads).
  • Incomer = the biggest breaker on each side (ACB first). Bus coupler = label with COUPLER.
    Everything else = outgoing feeder.
  • Extras (ZCT/ELR, DM/EMS, relays, lamps, ammeter/voltmeter, SPD) are found by registry.drawing_tag
    and given to the breaker in the same column (nearest by position).
  • Load names ("TO DB-1", "LIFT") go to the feeder below them.
  • Busbar rating + copper/aluminium from text like "630A HD COPPER BUSBARS". CT ratios from "400/5A".
  • Rated labels that match nothing → "Not recognized" note + log.
  ▼
SLD JSON, checked by pydantic (schema.SLD) + notes ("Read from the PDF text: 1 incomer, 17 feeders ...")
  + the panel's position on the page (so the UI can show a crop of just that panel)
```

When a PDF has **no usable text** (fewer than 20 characters, or fonts that give `(cid:..)` garbage), it is
treated as a picture and goes to OCR.

### 5.3 Reading an image or scanned PDF (OCR)

```
JPG / PNG / WEBP, or a PDF with no text
  │
  ├─ PDF page: pypdfium2 renders it to an image                     (ocr_reader.pdf_pages)
  │    scanned picture → its own resolution (200–300 dpi)
  │    vector drawing  → rendered larger (up to 600 dpi, max 9000 px a side)
  ├─ Image file: enlarged to at least 2500 px if smaller            (ocr_reader.image_pages)
  ▼
Image cut into 1600 px tiles with 160 px overlap                    (_ocr_image)
  RapidOCR shrinks big images, which would make small drawing text unreadable. Tiles keep it sharp.
  Blank tiles are skipped. Up to 4 pages.
  ▼
RapidOCR reads each tile → text boxes with a confidence score
  • score below 0.45 → dropped
  • vertical text (cable sizes along feeder lines) → dropped
  • common OCR slips fixed (_fix): O→0 and I/l→1 inside numbers, "63AFI"→"63AF/", "630AHD"→"630A HD"
  • the same text read twice in the overlap of two tiles → kept once (_dedupe)
  ▼
Positioned words (pixels converted to PDF points)
  ▼
pdf_reader.from_words(..., ocr=True)  ← the SAME rules as a CAD PDF (section 5.2)
  ▼
SLD + notes ("Read by OCR (no AI)", "OCR can misread small or blurry text. Please check the values.")
```

If OCR finds no breakers, the user is told the picture may be too small or blurry. Only when
`READ_DRAWINGS_WITH_AI=1` is set does the app ask the AI (`llm.read_drawing`). This is off by default.

### 5.4 Making an SLD drawing (prompt / Excel / edit → JPG + PDF + Excel)

```
Prompt or Excel BOM
  │ text_sld.py: split into items → classify each (registry) → attach accessories to their breaker
  │              → pick incomer / coupler → build sections
  ▼
SLD JSON  (schema.SLD: project, page, supply, busbar sections, sections with feeders / motors / params)
  ▼
validator.validate()   engineering checks (trip above frame, ACB below minimum, no incomer, ...)
  │  errors → autofix.suggest() offers a fixed version; nothing is drawn yet
  ▼
renderer.render()      matplotlib
  • page size A4–A0 from the SLD; sections are laid out in rows to fill the sheet
  • busbar at the bottom of each row; feeders go up; incomer devices hang below the busbar
  • each breaker: symbol from registry.shape() (X / bump / bump+tail / blade / fuse),
    label from registry.drawing_label() + rating_style() (e.g. "250AF/ 200AT TPN MCCB")
  • incomer slots, top to bottom, only when asked for: voltmeter, lamps, ammeter + CT, DM/EMS,
    relays, breaker, SPD, source (transformer / DG / LT supply)
  • feeder extras above each feeder: ZCT+ELR, CT+DM+EMS, relays, lamps
  • title block, border, section boxes
  ▼
backend/output/<drawing_no>_<time>.jpg   (preview)
backend/output/<drawing_no>_<time>.pdf   (vector, real page size, for printing and Edit PDF)
  ▼
bom_engine.build_bom()  → exporter.export_bom()  → <drawing_no>_<time>_BOM.xlsx
  (one sheet by section + one consolidated sheet; numbers from bom_rules.yaml)
```

The drawing style (symbols, label format, where meters sit) follows the consultant legend in
`config/symbol_legend.yaml` and the crops in `reference_sld/*.png`. Those are references for people. The code
draws the shapes itself; it does not copy those images.

### 5.5 Compare SLDs

```
User uploads 2–6 files (PDF, JPG/PNG/WEBP, or a saved SLD JSON). Max 30 MB each.
  │
  ▼  POST /api/compare/read, once per file                         (compare.read_sld)
  ├─ .json → loaded directly as an SLD                              source: "json"
  ├─ .pdf  → pdf_reader.read (section 5.2)                          source: "pdf"
  │          no text → OCR (section 5.3)                            source: "ocr"
  └─ image → OCR (section 5.3)                                      source: "ocr"
  │  (AI only if READ_DRAWINGS_WITH_AI=1)                           source: "ai"
  ▼
One drawing can hold several panels → one entry per panel ("file · panel"), with its page crop region
  ▼
compare.analyse() per panel: BOM (bom_engine), counts, summary (incomers, busbars, feeders, motors,
enclosure size), "Other" details
  ▼  POST /api/compare
compare.compare(): all panels of one uploaded file are added together into that SLD, then one row per
(category, item, spec, unit) with a quantity per SLD:
  same → in every SLD with the same qty   |   qty → in every SLD, different qty   |   only → missing in some
  ▼
Compare view (frontend CompareView.tsx): side-by-side table, totals, and a crop of each panel drawn with
pdf.js (PanelCrop.tsx)
  ▼  POST /api/compare/chat (optional)
Questions about the comparison go to the LLM with the computed facts. The model only quotes numbers that the
code calculated. It does not calculate them itself.
```

### 5.6 Edit PDF (changing an uploaded drawing)

```
Upload → saved as backend/pdf_edits/<id>/v0.pdf (deleted after 7 days)
  │ the browser shows it with pdf.js
  ▼
Prompt "replace ammeter with voltmeter"
  │ pdf_commands.parse(): rules turn it into a command (action, target, new)
  │   symbol names come from registry.symbols() (components.yaml `symbol:` blocks)
  ▼
pdf_editor.plan()  (PyMuPDF)
  • text pages: page.get_text() gives words + spans; page.get_drawings() gives lines / circles
  • pages without text: RapidOCR reads the page (started in the background on upload)
  • a meter = its token ("A", "V", "kWh"...) with a circle or box drawn around it (_enclosure);
    a circle exported as many short lines is also found
  • preview: revision clouds (red = remove, blue = change, green = add)
  ▼
pdf_editor.apply()
  • erase with redaction (white fill), write the new letter / text in the same place, size, direction
    and colour (Helvetica), or draw a new meter in the nearest free spot
  • saves v1.pdf, v2.pdf ... → Undo / Redo / go to any version → Download
```

### 5.7 What the pipeline cannot do (yet)

| Limit | Why |
|---|---|
| Drawings with no text labels, only symbol shapes | Recognition reads text, not shapes |
| Very small, blurry or compressed scans | OCR cannot read the text reliably |
| More than 10 PDF pages (text) / 4 pages (OCR) | Limits set for speed and memory (`MAX_PAGES`, `MAX_OCR_PAGES`) |
| A layout very different from the reference consultant style | Column / owner matching assumes labels stacked beside their breaker |
| New text in Edit PDF uses Helvetica | The drawing's own font is usually a subset that cannot be reused |

---

## 6. Anatomy of one component (YAML)

```yaml
  RCCB:                                        # id (UPPER_CASE). Never rename: saved SLDs use it
    name: Residual current circuit breaker     # shown to users
    category: breaker                          # breaker | meter | relay | accessory | switch
    words: [RCCB, ELCB, RESIDUAL CURRENT]      # every name that means this component
    patterns: []                               # regex, only when words are not enough
    skip_in_drawings: []                       # words NOT used when reading drawings
    shape: rcd                                 # symbol drawn (breakers only)
    label: RCCB                                # text on the drawing (default: the id)
    rating_style: rcd                          # af_at "250AF/200AT" | amp "63A" | rcd "40A,4P"
    pole_style: tpn                            # 4 poles written as TPN or 4P
    bom: [din_rail]                            # extra BOM lines: handle | din_rail | fuse_link
```

An accessory uses `kind` instead of `shape`, and can have an Edit PDF symbol:

```yaml
  VOLTMETER:
    name: Voltmeter
    category: meter
    kind: voltmeter
    words: [VOLTMETER, VOLT METER, VOLTAGE METER, V METER, VM]
    patterns: ['\bV\s*-?\s*METER', '\b0\s*-\s*\d+\s*V\b']   # V-METER, 0-500V
    skip_in_edit_pdf: [VM]                    # "remove VM" removes the text "VM", not every voltmeter
    symbol: {key: voltmeter, tokens: [V]}     # on drawings: a circle with "V" inside
```

The bottom of the file maps accessory kinds to feeder extras:

```yaml
feeder_extras:            # from prompts / Excel / edits
  ELR: {kinds: [elr, zct]}
  METERING: {kinds: [meter, ammeter], patterns: [METER]}
  PROTECTION: {kinds: [relay], words: [PROTECTION]}
  LAMPS: {kinds: [lamp], patterns: [INDICAT]}

drawing_tags:             # from PDF / scanned drawings
  ELR: [elr, zct]
  METERING: [meter]
  PROTECTION: [relay]
  LAMPS: [lamp]
  AV: [ammeter, voltmeter, selector]
  SPD: [spd]
```

---

## 7. When names clash or mean different things

### 7.1 The same name for two components

**Example:** someone adds `MCCB` to the RCBO words.

The registry **refuses the file** when the server starts or `/api/registry/reload` is called:

```
components.yaml has mistakes:
  word 'MCCB' is listed under both MCCB and RCBO: keep it in one
```

A name can belong to only one component. Ambiguity is caught before it reaches users.

### 7.2 One text names two components

**Example:** `32A RCBO`. The word RCBO is a breaker on its own, but the text could also look like MCB or RCCB.

**Rule: for breakers, the one higher in the file wins.** RCBO is listed above RCCB and MCB, so `32A RCBO` → RCBO.
When you add a more specific component (like `MCCB_TAPOFF`), put it **above** the general one (`MCCB`).

### 7.3 A name that means something else on a drawing

**Example:** in a prompt, `FUSE` means a fuse switch. On a drawing, a plain `2A FUSE` is the small fuse on a meter
tap, not a feeder.

Fix: keep the word, and also list it in `skip_in_drawings`:

```yaml
  FUSE_SWITCH:
    words: [SFU, FSU, SDF, FUSE]
    skip_in_drawings: [FUSE]
```

Words already handled this way:

| Component | Word | Why it is skipped on drawings |
|---|---|---|
| FUSE_SWITCH | `FUSE` | Meter tap fuse, not a feeder |
| ISOLATOR | `ISOL` | `63A TPN ISOL` is the local isolator at the load, not a panel feeder |
| AMMETER_SELECTOR | `AS` | "AS PER ..." notes |
| IDMTL_RELAY | `RELAY` | `EARTH LEAKAGE RELAY` is an ELR, not a protection relay |

`skip_in_edit_pdf` does the same for Edit PDF prompts. For example, `remove maximum demand` deletes that text
and does not delete every ammeter.

### 7.4 A new symbol with an existing name

**Example:** consultant B draws an MCCB with a different symbol, but still labels it `MCCB`.

The app reads **labels, not shapes**. If the label says MCCB, it is read as MCCB, whatever symbol the
consultant drew. Nothing needs to change.

If consultant B uses a **different label** for the same device (`MCB-M`, say), add that label to MCCB's `words`.

---

## 8. How to make changes

### Case 0: a user adds a component from the app (no code, no YAML editing)

**Components** in the top bar opens *My components*. The user gives a name, the label written on drawings
(like `SDU`), an optional description and rating (like `63A`), where it sits (Incoming or outgoing feeder), and
a picture of the symbol. The picture is traced into a filled outline with OpenCV (no AI) and shown as a preview
before saving. The rating is written before the label on the drawing (`63A SDU`). The BOM line is made from them:
item = name, spec = rating (or "to suit" the rating of the line it sits on) + description. A component drawn in
place of the breaker takes its rating from each feeder / the Incoming, and its description is added to the
breaker's BOM line.

| Where it is drawn | What it becomes |
|---|---|
| In place of the breaker | a new breaker type for the Incoming and for outgoing feeders (shape `custom`) |
| On the line | an extra drawn in the line just above the breaker (Incoming: `params.extras`; feeders / motors: `extras`) |
| Beside the line | the same, drawn left of the line with a short tap |

Saved to `config/user_components.yaml` (written by the app; `components.yaml` is never rewritten) and
`config/symbols/<key>.json` (outline) + `<key>.png` (the picture). Before a save, the whole registry is loaded
with the change; a clash (a word another component already uses, a taken id) is refused with a plain message
and nothing is written. The old user file is copied to `config/backups/`, then the registry reloads (no restart).

From then on the component is read and drawn everywhere: prompts and Excel BOMs (`100A MCCB with SDU`), edit
prompts (`add SDU to F2`, `add SDU to the incoming`), PDF / OCR reading and Compare (by its label), the BOM, and Edit PDF
(add / replace / remove, found by its label). Works on the Incoming, outgoing feeders and motor feeders (not on metering / bus coupler);
behaviour is limited to the three placements; on a drawing it is found by its label, not by its shape alone.

API: `GET/POST /api/user-components`, `PUT/DELETE /api/user-components/{id}`, `POST /api/user-components/trace`.

### Case A: a new name for an existing component (most common). YAML only.

1. Open `components.yaml` and add the name to `words`:
   ```yaml
   RCCB:
     words: [RCCB, ELCB, RESIDUAL CURRENT, RCD]
   ```
2. If the name means something else on drawings, also add it to `skip_in_drawings`.
3. Run the checks (section 9).

### Case B: a new breaker that looks like an existing one. YAML only.

1. Add a block to `components.yaml`, **above** the similar general component:
   ```yaml
   MCCB_TAPOFF:
     name: MCCB tap-off unit
     category: breaker
     words: [TAP OFF MCCB, MCCB TAP OFF]
     shape: bump
     label: MCCB TAP-OFF
     rating_style: af_at
     bom: [handle]
   ```
2. Add it to `options.yaml` → `feeder_types` (and `incomer_breakers` / `bus_coupler_breakers` if needed):
   ```yaml
   - {value: MCCB_TAPOFF, label: "MCCB tap-off"}
   ```
   This shows it in the UI, names it in the BOM, and stops the "kept as typed" note on PDFs.
3. Run the checks.

### Case C: a new meter, relay or accessory. YAML only, if it fits an existing group.

1. Add a block with the right `kind`:
   ```yaml
   POWER_ANALYZER:
     name: Power analyzer
     category: meter
     kind: meter                         # → counts as METERING
     words: [POWER ANALYZER, PA METER]
     symbol: {key: pa, tokens: [PA]}     # optional: for Edit PDF
   ```
2. Run the checks.

What each `kind` turns on:

| kind | Effect |
|---|---|
| `meter`, `ammeter` | Feeder: METERING. Incomer: meter / ammeter |
| `elr`, `zct` | Feeder: ELR |
| `relay` | Feeder / incomer: PROTECTION |
| `lamp` | LAMPS |
| `voltmeter`, `selector` | Incomer: ammeter / voltmeter |
| `spd` | Incomer: surge arrester |
| `ct` | Current transformer (CT ratio) |
| `ats` | Changeover (reported as "not drawn yet") |

### Case D: a completely new symbol shape. Small code change.

| Step | File | What to do |
|---|---|---|
| 1 | `renderer.py`, class `_P` | Add a drawing method, e.g. `def contactor(self, x, y): ...` (lines / circles) |
| 2 | `renderer.py`, function `_breaker()` | Add `elif shape == "contactor": p.contactor(x, cy)` |
| 3 | `registry.py`, class `Component` | Add `"contactor"` to the allowed `shape` values |
| 4 | `components.yaml` + `options.yaml` | As in Case B, with `shape: contactor` |
| 5 | `tests/test_registry.py` | Add a test for it |

### Case E: a rule change

| What changes | Where |
|---|---|
| A name, alias or regex | `components.yaml` |
| Which kinds give which feeder extra | `components.yaml` → `feeder_extras` / `drawing_tags` |
| BOM quantities, specs, busbar sizes | `bom_rules.yaml` |
| UI choices, limits, page sizes | `options.yaml` |
| Engineering checks (ACB minimum rating, etc.) | numbers in `bom_rules.yaml`; logic in `validator.py` / `autofix.py` |
| A new feeder extra group (beyond ELR / METERING / PROTECTION / LAMPS) | Code: `renderer.py` slot, `bom_rules.yaml` extras, `options.yaml` `feeder_extras`, `schema.py` check |
| Incomer layout order or style | Code: `renderer.py` (`_below_slots`, `_draw_below`) |

---

## 9. Checks after every change

```powershell
cd backend
.venv\Scripts\python registry.py validate                 # 1. Is the YAML correct?
.venv\Scripts\python registry.py check "100A TAP OFF MCCB" # 2. How is this label read?
.venv\Scripts\python -m tests.test_registry               # 3. Registry tests
.venv\Scripts\python -m tests.test_flow                   # 4. Whole-flow tests
```

Then load the change by **restarting the backend**, or by calling `POST /api/registry/reload`.

- If the YAML has a mistake, the reload is refused, the message says what is wrong, and the old configuration
  keeps working.
- `uvicorn --reload` only watches `.py` files. After a YAML edit, use the reload call or restart.

`registry.py check` shows how a label is read in both contexts:

```
> python registry.py check "63A TPN ISOL"
prompt / Excel / edit: ISOLATOR
  breaker type: ISOLATOR
drawing (PDF / OCR): nothing matched (unrecognized)
```

---

## 10. Unknown symbols: the process

1. A user uploads a drawing that contains `63A TPN XYZ`.
2. The app **does not guess**. The label is not drawn and not added to the BOM.
3. The user sees a note: `Not recognized (not drawn, add to config/components.yaml if needed): "63A TPN XYZ"`.
   Prompts and Excel BOMs show `Not drawn: ...`.
4. The label is saved to `backend/logs/unrecognized.jsonl`.
5. Someone reviews it, weekly for example:
   ```powershell
   .venv\Scripts\python registry.py unrecognized
   ```
   or opens `GET /api/registry/unrecognized`.
6. Decide which case it is (A–D), update the YAML, run the checks, reload.

"Unknown" on a drawing means a label with a **rating and poles** (looks like a device) that no component matches.
Notes, titles and text that has nothing to do with devices are not reported.

---

## 11. Is it production-ready? How accurate is it?

### What was verified

The registry change was tested against the code that came before it:

| Test | Result |
|---|---|
| 24 real uploaded PDFs (21 with text, 3 scanned / OCR) | Output identical to before (SLD, notes, BOM) |
| Sample prompts, an Excel BOM, 16 edit prompts, 19 Edit PDF prompts | Identical to before |
| Rendered drawings of 5 sample SLDs | Pixel-identical images |
| Existing flow tests + 10 new registry tests | All pass |

A few behaviours were improved on purpose (EFR / RCM / shunt trip / plural "relays" are now read; "digital power
meter" is now a DM, not a kW meter). Each one was reviewed.

### Accuracy: an honest picture

There is **no measured accuracy percentage yet**. That needs a set of drawings with checked, correct answers,
which does not exist yet. What can be said:

| Input | Expected quality | Why |
|---|---|---|
| CAD-exported PDFs in the reference consultant style | **High** | Real text; labels follow the known format |
| PDFs from other consultants | **Medium**, improves as names are added | New labels show up as "Not recognized" until added |
| Scanned PDFs / photos (OCR) | **Lower** | OCR misreads letters (`0`/`O`, `1`/`I`); bad scans give bad text |
| Prompts and Excel BOMs | **High** when written item by item | Rules follow the documented format |
| Drawings with **no labels**, only shapes | **Not supported** | The app reads text, not symbol shapes |

Rule-based recognition does not "drift": the same input always gives the same output. When it is wrong, it is
wrong in a predictable way, and one YAML line fixes it.

### Can it go to production as it is?

**Yes, for the current scope** (single server, the team edits the config, CAD PDFs and prompts), with these
conditions:

1. **Keep the project in git.** `components.yaml` is now important. Git gives history, review and rollback.
2. **Run the checks (section 9) before every deploy.**
3. **Review `logs/unrecognized.jsonl` regularly.** This is how accuracy improves over time.
4. **Build a small accuracy test set:** 20–30 real drawings with checked correct BOMs. Then accuracy can be
   measured, and any change can be tested against it.
5. **The BOM stays "preliminary".** An engineer verifies it, as the README says.

### Production risks

| Risk | Mitigation |
|---|---|
| A short word causes wrong matches (`AS`, `AM`, `CT`) | `skip_in_drawings` / `skip_in_edit_pdf`; test with `registry.py check` before adding |
| A wrong YAML edit | Validation stops start-up / reload with a clear message; the old configuration stays |
| New consultant formats | "Not recognized" notes + log; add the names |
| Poor scan quality | OCR limits; ask for CAD PDFs where possible |
| A brand-new symbol shape | Needs a small renderer change (Case D) |
| Only one person knows the YAML | This document + the comments at the top of `components.yaml` |

---

## 12. Do we need a database, admin panel or AI?

| Option | Needed now? | When it becomes worth it |
|---|---|---|
| **YAML config** (current) | ✅ Yes | — |
| **Database** (free SQLite) | ❌ No | Non-developers edit rules from a browser, or many servers share rules |
| **Admin panel** | ❌ No | Many unknown labels need a quick "add as alias" button (the API already exists) |
| **AI / ML model** | ❌ No | Drawings arrive with **no text labels**. Then free OpenCV template matching or a small YOLO model, trained on our own symbols |
| **Paid AI** | ❌ No | Not planned |

Rule of thumb: the YAML file handles everything that is "a new name" or "a new component like an old one". Code
changes are needed only for a new symbol shape, a new extra group or a new layout style.

---

## 13. Quick reference

```
Add a name               → components.yaml: words
Name means something else
  on drawings            → components.yaml: skip_in_drawings
New breaker, old shape   → components.yaml block (above the general one) + options.yaml feeder_types
New meter / relay        → components.yaml block with the right kind
New symbol shape         → renderer.py (_P method + _breaker branch) + registry.py shape list + YAML
BOM numbers              → bom_rules.yaml
Check the file           → python registry.py validate
Test a label             → python registry.py check "<label>"
See unknown labels       → python registry.py unrecognized
Load changes             → restart, or POST /api/registry/reload
Run tests                → python -m tests.test_registry ; python -m tests.test_flow
```
