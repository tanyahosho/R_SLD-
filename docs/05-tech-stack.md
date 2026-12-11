# 5. Tech stack and why

**Rule for every choice:** free and open source, works offline, no paid service required.

## At a glance

```mermaid
flowchart LR
    F["Website<br/>React + TypeScript + Vite"] -->|JSON| B["Server<br/>Python + FastAPI"]
    B --> P["PDF tools<br/>pdfplumber, PyMuPDF, RapidOCR"]
    B --> D["Drawing<br/>matplotlib"]
    B --> X["Excel<br/>openpyxl, pandas"]
    B -.->|optional| AI["AI<br/>Ollama / Gemini"]
```

**In short:** A React website, a Python server, and free libraries for PDF, drawing and Excel.

## Frontend

| Technology | Used for | Why this one | License |
|---|---|---|---|
| **React 19** | The whole UI | Most widely known UI library, so it's easy to hire for and find help with | MIT |
| **TypeScript 5.8** | Type safety | Catches mistakes in API shapes (`types.ts` mirrors the backend models) | Apache-2.0 |
| **Vite 6** | Dev server + build | Very fast reloads; simple proxy to the backend | MIT |
| **pdfjs-dist (pdf.js)** | Showing PDFs (Compare, Edit PDF) | Mozilla's PDF renderer, the standard for PDFs in browsers | Apache-2.0 |
| **@fontsource Barlow / Barlow Condensed** | Fonts | Bundled locally, so there are no Google Fonts calls and it works offline | OFL-1.1 |
| **Plain CSS** (`index.css`) | Styling | No extra framework to learn; full control over the look | n/a |
| **ESLint + typescript-eslint** | Lint | Standard React lint rules | MIT |

No state library (Redux and the like) and no UI kit: the app is small enough for React state and plain components.

## Backend

| Technology | Used for | Why this one | License |
|---|---|---|---|
| **Python 3.14** | Backend language | Best free libraries for PDF, OCR, drawing and Excel | PSF |
| **FastAPI** | REST API (`app.py`) | Fast, typed, automatic request validation and docs at `/docs` | MIT |
| **Uvicorn** | ASGI server | Standard server for FastAPI | BSD-3 |
| **Pydantic 2** | SLD JSON models (`schema.py`) | One definition that validates every input (rules, uploads, AI) | MIT |
| **PyYAML** | Config files | Rules and components readable and editable without code | MIT |
| **matplotlib** | Drawing the SLD (`renderer.py`) | Precise vector drawing; saves the same figure as PDF and JPG | PSF-based (BSD-style) |
| **openpyxl** | Reading Excel BOMs, writing the BOM workbook | Pure Python Excel, no Office needed | MIT |
| **pandas** | Building the Excel BOM tables (`exporter.py`) | Easy grouping (by section / consolidated) | BSD-3 |
| **pdfplumber** | Reading text and positions from CAD PDFs (`pdf_reader.py`) | Gives every word with its exact position, which is needed to group labels | MIT |
| **PyMuPDF** | Editing PDFs (`pdf_editor.py`) | The only free library that can find, redact and rewrite text and draw in an existing PDF well | **AGPL-3.0** (see note) |
| **pypdfium2** | Rendering PDF pages to images for OCR | Fast, Chrome's PDF engine | Apache-2.0 / BSD |
| **RapidOCR (onnxruntime)** | Reading scanned drawings (`ocr_reader.py`) | Free, offline, good on small drawing text; no GPU needed | Apache-2.0 |
| **Pillow, NumPy** | Image handling for OCR and PDF edits | Standard | HPND / BSD |
| **python-dotenv** | Loading `.env` | Standard | BSD-3 |
| **google-genai** | Optional Gemini fallback (`llm.py`) | Only used if a key is set | Apache-2.0 |

> **Unused dependency:** `schemdraw` is in `requirements.txt` but no code imports it (`renderer.py` draws with
> matplotlib directly). It can be removed. See [roadmap](10-roadmap.md).

## Optional AI (fallback only)

`llm.py` tries the providers in this order, using the first one configured in `.env`:

| Order | Provider | Cost | Notes |
|---|---|---|---|
| 1 | **Ollama** + an open model (e.g. `qwen2.5:7b`) | Free, no limit | Runs on the same computer (~8 GB RAM) |
| 2 | **Any OpenAI-compatible API** (`AI_BASE_URL`) | Depends on the provider | e.g. Alibaba Model Studio |
| 3 | **Gemini** | Free tier with a limit | |

None is required. Switching provider means editing only `llm.py`.

## Why Python and React, and not something else?

| Question | Answer |
|---|---|
| Why Python for the backend? | The core work is PDF reading and editing, OCR, drawing and Excel. Python has the most mature free libraries for all of them (PyMuPDF, pdfplumber, RapidOCR, matplotlib, openpyxl). |
| Why not .NET? | Possible, but PDF editing (PyMuPDF) and SLD drawing (matplotlib) have no equally good free .NET equivalent, so it would be a rewrite of about 8,600 lines with real risk. See [FAQ](11-faq.md). |
| Why not Node.js for the backend? | Same reason: weaker free PDF-edit and OCR libraries. |
| Why React? | Popular, simple, and fits a chat-plus-viewer UI. |
| Why no database? | Not needed yet: config is in YAML (reviewed in git), state is in the browser, and history is JSON files. See the FAQ for when to add one. |
| Why rules instead of AI? | Free, offline, instant, the same result every time, and fixable with one YAML line. AI is a fallback only. |

## License note: PyMuPDF (AGPL-3.0)

PyMuPDF is free, but AGPL requires that if the app is offered to **external users over a network**, its source code
must be made available to them. For **internal company use only**, this is normally not an issue. If the app is ever
sold or offered to outside customers, either buy the commercial PyMuPDF license (paid), or replace PyMuPDF in
`pdf_editor.py` and `pdf_symbols.py` with permissive libraries such as pypdfium2 or pikepdf. This is listed as an
open question in the [FAQ](11-faq.md#open-questions).
