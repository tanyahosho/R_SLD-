# 4. Workflows

How each feature works from click to result. Each section names the frontend file, the endpoint and the backend
modules involved, so you can follow it in the code.

---

## 4.1 Generate an SLD from a prompt

**UI:** Generate SLD, then the chat box. **Endpoint:** `POST /api/chat`. **Code:** `app.py: chat()`,
`text_sld.py`, `text_edit.py`.

```mermaid
flowchart TD
    A["Engineer types a message"] --> B{"Is there a drawing already?"}
    B -->|"No, or says new panel"| C["Make a new panel from the text"]
    B -->|Yes| D["Change the current panel"]
    C --> E{"Did the rules understand it?"}
    D --> E
    E -->|Yes| G["Draw it + build the BOM"]
    E -->|No| F["Ask the AI if it is set up,<br/>else tell the user what to fix"]
    F -->|"AI answered"| G
```

**In short:** The first message makes a panel, later messages change it. Rules first, AI only as a backup.

**How the prompt is read (`text_sld.py`):**

```mermaid
flowchart LR
    A["Prompt"] --> B["Split into items<br/>at ; , or new line"]
    B --> C{"What is each item?"}
    C -->|"breaker + rating"| D["Breaker"]
    C -->|"kW + motor"| E["Motor"]
    C -->|"with ..."| F["Accessories of that item"]
    C -->|"nothing matches"| G["Shown as Not recognized"]
```

**In short:** The prompt is cut into items, and each item is recognised by its words.

- Incomer = the item marked incomer / main / I/C, else the first and biggest breaker.
- Two incomers or a bus coupler give two busbar sections.
- Page size = from the prompt, else from the number of feeders (A3 to A0).

## 4.2 Generate from an Excel BOM

**UI:** "Upload Excel BOM" under the prompt. **Endpoints:** `POST /api/generate/excel`, then
`POST /api/generate/set` for "Draw all panels in one PDF". **Code:** `text_sld.py` (Excel path, uses openpyxl),
`renderer.py: render_set()`.

```mermaid
flowchart LR
    A["Excel file"] --> B["Find the header row<br/>and the columns"]
    B --> C["Split into panels<br/>by Board column,<br/>title rows or sheets"]
    C --> D["Draw the first panel"]
    C --> E["A button for<br/>each other panel"]
    C --> F["Draw all panels<br/>in one PDF"]
```

**In short:** One Excel file can hold many panels; the first is drawn right away, and all of them can be drawn into
one PDF.

How the sheet is read:

- **Header row:** the row with several short column names (a long title line above it is skipped).
- **Description:** the Item / Description column, joined with a separate Specification / Rating column
  (`MCCB 4P` + `250AF/250AT` = `MCCB 4P 250AF/250AT`).
- **Panels:** a Board / Panel / DB column gives each row's board. A Section column holding Incoming / Outgoing / Others
  is a part of the panel, not a panel name. Without a board column, a row with only a name starts a new panel, and
  each sheet is a panel.
- **Feeder / Tag column:** the feeder's load name (`DB.L1.EXT.OGB-1`), or "Incomer" for the incomer.
- **Summary sheets** (board summary, consolidated BOM, cable schedule, notes) are left out when another sheet lists
  the items per board.
- **Control fuses:** the description or the Feeder / Tag cell says what one feeds ("Incomer - DM" = the DM's
  supply fuse, "Incomer - lamps" = the lamp fuse). Such a row marks that fuse on the drawing, and its rating (4A) is
  written there and used in the BOM.
- **Not drawn, listed in the notes:** other control fuses and MCBs (SPD back-up, control wiring),
  "Others (field)" items outside the board, enclosure and earth bar rows.
- The rows under a breaker (CTs, meters, relays, lamps) are attached to that breaker. Busbar, busduct and enclosure
  rows set the panel parts.
- **Indicating lamps:** one set is L1 L2 L3 with its 2A fuse (one per phase), so a row of N lights under a breaker
  row of several ways puts a set on the first N / 3 ways ("6 Nos indicating lights" under 3 fuse ways = 2 sets). A
  2A fuse row (or a fuse / MCB for the lamps) is the fuse drawn with each set: pointing at it marks those fuses, and
  pointing at the lights row marks only the lamps. More lights than one set per way can show are listed in the notes.

**All panels together** (`render_set`): when the Excel file has several panels they are drawn together right after the
upload, like a consultant's board schedule. Every panel is drawn at one text size and placed left to right, then in
rows. With page size "Auto" (top bar) every board goes on **one A0 sheet**, with smaller text if needed (half size at
most). With a chosen page size they go on as many sheets of that size as it takes. A board too wide for a sheet
wraps into more rows; when everything fits one sheet with room to spare it is drawn larger. Output: one PDF, a JPG
and a small preview per sheet, and one BOM Excel with every section named by its panel. "Draw all panels together
again" in the chat redraws them, for example after choosing another page size.

**Incomer layout:** an ACB incomer (or any incomer with ammeter / voltmeter) uses the main switchboard layout
(`reference_sld/incomer.png`). An MCCB / isolator incomer without ammeter / voltmeter uses the sub-board layout of the
reference SB boards: surge arrester at the busbar, CT + DM (EMS or BMS), ZCT + ELR + S/T tripping the breaker, the
breaker, and the lamps below it.

## 4.3 The generate pipeline (shared by every feature that draws)

**Code:** `app.py: _generate()`. Called by chat, Excel, wizard and `POST /api/generate`.

```mermaid
flowchart TD
    A["SLD JSON"] --> B{"Any errors?"}
    B -->|Yes| C["Show the errors +<br/>a one-click fix"]
    B -->|No| D["Draw it: PDF + JPG"]
    D --> E["Build the BOM"]
    E --> F["Make the Excel file"]
    F --> G["Show everything on screen"]
```

**In short:** Check first, then draw, then the BOM and Excel.

Files are named `<drawing_no>_<time>.jpg/.pdf` and `..._BOM.xlsx` in `backend/output/`. The drawing number
is `OL-YYYYMMDD-NNN`.

## 4.4 Edit components (form editing)

**UI:** "Edit components" above the chat, or "Edit SLD" in Compare. **Endpoints:** `POST /api/wizard/from_sld`,
then `/api/wizard/*`, then `POST /api/wizard/build`. **Code:** `steps.py`, `sld_builder.py`,
`components/SectionEditor.tsx`.

```mermaid
flowchart LR
    A["Current drawing"] --> B["Open it as a form<br/>one card per section"]
    B --> C["Change, add or<br/>delete sections"]
    C --> D["Check"]
    D --> E["Generate again<br/>same drawing number"]
```

**In short:** The drawing opens as an editable form, and is drawn again after the changes.

The wizard is a **state machine with no server session**: the full state is a JSON dict that the frontend sends
back every time. "Back" just restores the previous state in the browser. (The step-by-step guided wizard is no
longer shown in the UI, but its endpoints still power Edit components.)

## 4.5 Compare SLDs

**UI:** Compare SLDs. **Endpoints:** `POST /api/compare/read` (per file), `POST /api/compare`,
`POST /api/compare/chat`. **Code:** `compare.py`, `pdf_reader.py`, `ocr_reader.py`, `components/CompareView.tsx`.

```mermaid
flowchart TD
    A["Upload a file"] --> B{"What kind?"}
    B -->|"PDF with text"| C["Read the text"]
    B -->|"Scan or photo"| D["OCR: read the text<br/>from the picture"]
    B -->|JSON| E["Use it as is"]
    C --> F["One SLD per panel"]
    D --> F
    E --> F
    F --> G["BOM for each"]
    G --> H["Side-by-side table"]
```

**In short:** Every file becomes SLDs, every SLD gets a BOM, and the BOMs are lined up side by side.

**How a CAD PDF is read (`pdf_reader.py`):** words, then lines, then labels (lines stacked and left aligned, such as
`250AF/ 200AT` / `TPN MCCB`), then each label matched through the registry, then the labels grouped into panels
and sections by position. Labels nothing matched become "Not recognized" notes.

**Many pages, many panels:** up to 60 pages and 150 panels per file are read (a note says so when a file is larger).
On one sheet, each board is found by its info line (`I.C = 36kA ...`). Boards in several rows are split row by row:
the border between two rows is the widest empty band of text between them, then each row is split left to right.
Scanned PDFs are read with OCR for the first 4 pages only (each page takes a while); a note says so.

## 4.6 Edit PDF

**UI:** Edit PDF. **Endpoints:** `/api/pdf/open`, `/api/pdf/{id}/plan`, `/apply`, `/undo`, `/redo`, `/goto`,
`/download`. **Code:** `pdf_commands.py`, `pdf_editor.py`, `pdf_symbols.py`, `frontend/src/pdfedit/`.

```mermaid
flowchart LR
    A["Upload a PDF"] --> B["Type a change"]
    B --> C["Preview<br/>red = remove<br/>blue = change<br/>green = add"]
    C --> D["Apply"]
    D --> E["New version<br/>undo, redo, download"]
```

**In short:** Type, preview, apply. Every apply is a new version you can go back from.

| Prompt | What happens on the PDF |
|---|---|
| `replace ammeter with voltmeter` | The letter inside the meter circle changes; the circle stays |
| `remove the ammeter`, `delete "SPARE"` | The symbol or text is removed (redaction) |
| `change 630A to 800A`, `MCCB -> ACB` | The label is rewritten in the same place, size, direction and colour |
| `add a voltmeter next to the ammeter` | A new symbol (`pdf_symbols.py`) in the nearest free spot |
| Select area + `erase` / `add text "X"` | Limited to that box |

## 4.7 History

**Endpoints:** `GET/PUT/DELETE /api/history/{id}`, `GET /api/history`. **Code:** `history.py`,
`components/HistoryDialog.tsx`.

The frontend saves the whole chat (messages, wizard state, last result) after each change with `PUT`. The backend
only stores and lists the JSON files.

## 4.8 Change the component list (developer workflow)

```mermaid
flowchart LR
    A["A label shows<br/>Not recognized"] --> B["Add the name to<br/>components.yaml"]
    B --> C["Run the checks"]
    C --> D["Reload the server"]
    D --> E["Commit"]
```

**In short:** Teaching the app a new name is a one-line YAML change.

Details: [COMPONENT_REGISTRY.md](COMPONENT_REGISTRY.md), sections 8 to 10.

## 4.9 Development workflow (for the team)

```mermaid
flowchart LR
    A["Task"] --> B["New branch"] --> C["Code +<br/>update docs"] --> D["Run checks"] --> E["Pull request"] --> F["Review"] --> G["Merge"]
```

**In short:** The normal git flow.

> Branch naming, PR rules and CI are not set up yet. See [open questions](11-faq.md#open-questions).
