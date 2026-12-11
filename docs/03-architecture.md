# 3. Architecture

## 3.1 System context

```mermaid
flowchart LR
    U["Engineer"] --> F["Website<br/>React"]
    F --> B["Server<br/>Python"]
    B --> R["Rule files<br/>YAML"]
    B --> D["Saved files<br/>drawings, history"]
    B -.->|"only if the rules fail"| AI["AI<br/>optional"]
```

**In short:** A website talks to a Python server. The server uses rule files and saves its results as files. AI is optional.

- **No database.** All state is files on disk or JSON sent by the browser.
- **No login.** Everyone who can open the app sees the same history.
- **No required external service.** The AI is optional.

## 3.2 Layers

```mermaid
flowchart TB
    L1["1. Screen<br/>what the user sees and clicks"] --> L2["2. API<br/>receives each request"]
    L2 --> L3["3. Readers<br/>turn any input into SLD JSON"]
    L3 --> L4["4. SLD JSON<br/>one standard panel format"]
    L4 --> L5["5. Outputs<br/>drawing, BOM, Excel, compare"]
    L2 --> E["Edit PDF<br/>changes the PDF directly"]
```

**In short:** A request goes down the layers: screen → API → reader → SLD JSON → output. Edit PDF is a side path.

| Layer | Files | What it does |
|---|---|---|
| 1. Screen | `frontend/src/` (`App.tsx`, `components/`, `pdfedit/`) | Shows the chat and drawings, keeps the working state, sends it with every call |
| 2. API | `backend/app.py` | Checks the request, calls one module, turns errors into readable messages |
| 3. Readers | `text_sld.py`, `text_edit.py`, `pdf_reader.py`, `ocr_reader.py`, `steps.py`, `sld_builder.py`, `llm.py` | Each input type has its own reader; all of them output the same SLD JSON |
| 4. SLD JSON | `schema.py`, `registry.py` | Defines the standard format and the component names |
| 5. Outputs | `validator.py`, `autofix.py`, `renderer.py`, `bom_engine.py`, `other.py`, `exporter.py`, `compare.py` | Only read SLD JSON; they don't care where it came from |
| Edit PDF | `pdf_commands.py`, `pdf_editor.py`, `pdf_symbols.py` | Changes the uploaded PDF itself, without redrawing it |

## 3.3 The central idea: everything becomes SLD JSON

This is the most important thing to understand in the codebase.

```mermaid
flowchart LR
    I1["Text prompt"] --> S(["SLD JSON<br/>one standard format"])
    I2["Excel BOM"] --> S
    I3["PDF or image"] --> S
    I4["Edit form"] --> S
    S --> O1["Drawing"]
    S --> O2["BOM + Excel"]
    S --> O3["Compare table"]
```

**In short:** Many inputs, one format in the middle, many outputs.

Because of this:
- A **new input type** needs only a new reader that outputs SLD JSON. Drawing, BOM and compare work automatically.
- A **new output** (for example DXF export) needs only a function that reads SLD JSON.
- To debug, look at the SLD JSON first: is the input reading wrong, or the output?

## 3.4 Rules first, AI as a fallback

```mermaid
flowchart TD
    A["User input"] --> B{"Can the rules read it?"}
    B -->|Yes| C["Done"]
    B -->|No| D{"Is AI set up?"}
    D -->|Yes| E["AI reads it"] --> C
    D -->|No| F["Tell the user what to fix"]
```

**In short:** Rules always go first. AI is only a backup.

The AI is only asked to output the **same SLD JSON / command format** that the rules produce. It is validated by
the same `schema.py`, so a bad AI answer is caught like any bad input.

## 3.5 Component registry

Every reader and every output asks `registry.py` about component names. The names live in one YAML file.

```mermaid
flowchart LR
    Y["components.yaml<br/>every component and its names"] --> R["registry.py<br/>which component is this text?"]
    R --> U["Used by every reader,<br/>the drawing and the BOM"]
    R -->|"unknown text"| L["Log file<br/>add it later"]
```

**In short:** One list of components, used by the whole app. Unknown text is logged, never guessed.

Full details: [COMPONENT_REGISTRY.md](COMPONENT_REGISTRY.md).

## 3.6 State and storage

| Data | Where it lives | Who owns it |
|---|---|---|
| Wizard state | Browser memory, sent with every wizard call | Frontend |
| Current SLD in a chat | Browser memory, sent with every chat or generate call | Frontend |
| Saved chats | `backend/history/<id>.json` | Backend stores, frontend decides the content |
| Generated files | `backend/output/` served at `/files/` | Backend |
| Edit PDF documents + versions | `backend/pdf_edits/<doc_id>/` (deleted after 7 days) | Backend |
| Unknown labels | `backend/logs/unrecognized.jsonl` | Backend |
| Rules and components | `backend/config/*.yaml` (in git) | Developers |

The server keeps **no session**. Any request can be served by any backend process, but the folders above
are local disk, so running more than one server needs shared storage (see roadmap).

## 3.7 Deployment

```mermaid
flowchart LR
    A["npm run build<br/>makes the website files"] --> B["One Python server<br/>port 8000"]
    B --> C["Website"]
    B --> D["API"]
    B --> E["Generated files"]
```

**In short:** In production, one Python server serves everything.

`app.py` serves `frontend/dist` when it exists, so production is one Python process on one port. A reverse proxy
(nginx, IIS) in front is recommended for HTTPS. Hosting is still an open question (see [FAQ](11-faq.md#open-questions)).

## 3.8 Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| Rules instead of AI for reading | Free, offline, instant, the same result every time, easy to fix with one YAML line | Every new label style must be added by hand |
| YAML config instead of a database | Easy to read, reviewed in git, no server to run | Non-developers can't edit it from the UI |
| Stateless server (state in the browser) | Simple; no sessions to expire; easy to scale | Larger request bodies |
| One SLD JSON for every input | New inputs and outputs plug in independently | The schema must grow carefully (all readers depend on it) |
| Edit PDF works on the PDF, not on SLD JSON | Keeps the consultant's drawing exactly as it is, and changes only what was asked | Separate, more complex code (`pdf_editor.py`) |
| PDF editor loaded lazily in the frontend | pdf.js is large; the other features load faster | A short "Loading..." on first open |
| Files on local disk | No infrastructure needed | Not ready for several servers; `output/` grows |
