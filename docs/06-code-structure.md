# 6. Code structure

## Folder tree

```
reverse iSLD/
├── README.md                    User guide: prompt formats, edit commands, run commands
├── .gitignore
├── docs/                        ← you are here (developer documentation)
├── reference_sld/               PNG crops of the consultant reference drawings (the style to match)
│
├── backend/                     Python 3.14 + FastAPI
│   ├── app.py                   All HTTP routes; serves frontend/dist in production
│   ├── requirements.txt
│   ├── .env.example             Optional AI settings (copy to .env)
│   │
│   │   # Core
│   ├── schema.py                Pydantic models of the SLD JSON + YAML config loader
│   ├── registry.py              Loads components.yaml; "which component is this text?"; CLI tools
│   │
│   │   # Input readers (input → SLD JSON)
│   ├── text_sld.py              Prompt / Excel BOM → SLD (rules, no AI)
│   ├── text_edit.py             Edit prompt + current SLD → changed SLD (rules, no AI)
│   ├── steps.py                 Wizard state machine (questions, answers, sections)
│   ├── sld_builder.py           Wizard state ↔ SLD; drawing numbers
│   ├── pdf_reader.py            CAD PDF text + positions → SLD(s), one per panel
│   ├── ocr_reader.py            Scanned PDF / image → positioned words (RapidOCR)
│   ├── llm.py                   Optional AI fallback (Ollama / OpenAI-compatible / Gemini)
│   │
│   │   # Outputs (SLD JSON → results)
│   ├── validator.py             Engineering checks: errors block, warnings don't
│   ├── autofix.py               Suggested fixes for validation errors
│   ├── renderer.py              SLD → JPG + vector PDF (matplotlib), reference style
│   ├── bom_engine.py            SLD → BOM lines (rules from bom_rules.yaml)
│   ├── other.py                 "Other" section: enclosure, busbar, header (PROVISIONAL)
│   ├── exporter.py              BOM → Excel (by section + consolidated)
│   ├── compare.py               Read uploads, BOM each, side-by-side table, chat context
│   ├── history.py               Saved chats as JSON files
│   │
│   │   # Edit PDF (separate tool, works on the PDF itself)
│   ├── pdf_commands.py          Edit prompt → one command (rules)
│   ├── pdf_editor.py            Find symbols / text, plan, apply, undo / redo, versions
│   ├── pdf_symbols.py           How each symbol is drawn when added to a PDF
│   │
│   ├── config/                  All rules and numbers (see 09-configuration.md)
│   │   ├── components.yaml      Every component: names, symbol, BOM extras
│   │   ├── options.yaml         Enums, chips, page sizes, limits
│   │   ├── section_templates.yaml  Wizard questions, defaults, section widths
│   │   ├── bom_rules.yaml       Busbar table, factors, accessories, validation limits, "Other"
│   │   └── symbol_legend.yaml   Reference legend (documentation only, not read by code)
│   │
│   ├── tests/
│   │   ├── test_flow.py         Wizard, generate, BOM, edit flows
│   │   ├── test_registry.py     Component registry rules
│   │   ├── sample_sld.json      Example SLD (single busbar)
│   │   └── two_bus.json         Example SLD (two busbar sections)
│   │
│   ├── output/                  (runtime, git-ignored) generated JPG / PDF / Excel
│   ├── history/                 (runtime, git-ignored) saved chats
│   ├── pdf_edits/               (runtime, git-ignored) Edit PDF versions, 7 days
│   └── logs/                    (runtime, git-ignored) unrecognized.jsonl
│
└── frontend/                    React 19 + TypeScript + Vite
    ├── index.html
    ├── package.json
    ├── vite.config.ts           Dev port 5180; proxies /api and /files to :8000
    ├── public/favicon.svg
    └── src/
        ├── main.tsx             Entry point
        ├── App.tsx              Top bar, modes, chat, wizard / generate flow, history
        ├── api.ts               All calls to /api (except Edit PDF)
        ├── types.ts             TypeScript types matching the backend models
        ├── describe.ts          Human-readable text for SLD parts
        ├── index.css            All styles
        ├── components/
        │   ├── Dock.tsx         Bottom of the chat: chips, review tree, text box, Excel upload
        │   ├── Workspace.tsx    Right side: drawing, BOM, downloads
        │   ├── CheckPanel.tsx   Errors, warnings, "apply suggested fix"
        │   ├── SectionEditor.tsx  Edit one section (Edit components)
        │   ├── PanelPreview.tsx   Front view of the panel + "Other" details
        │   ├── CompareView.tsx  Compare SLDs: uploads, viewer, table, chat
        │   ├── PanelCrop.tsx    Shows one panel's area of a PDF page
        │   └── HistoryDialog.tsx  Saved chats list
        └── pdfedit/             Loaded only when Edit PDF is opened
            ├── PdfEditView.tsx  Prompt, plan preview, apply, versions
            ├── PdfViewer.tsx    Pages, zoom, pan, revision clouds, area select
            ├── api.ts           Calls to /api/pdf
            └── pdfedit.css
```

## Where do I change...?

| I want to... | File(s) |
|---|---|
| Add another name for a component | `config/components.yaml` (`words`) |
| Add a new component that looks like an existing one | `config/components.yaml` + `config/options.yaml` |
| Add a new symbol shape | `renderer.py` (+ `pdf_symbols.py` for Edit PDF), see COMPONENT_REGISTRY.md case D |
| Change a busbar size, factor or limit | `config/bom_rules.yaml` |
| Change BOM items or accessories | `config/bom_rules.yaml`, then `bom_engine.py` if it is new logic |
| Support a new prompt phrase | `text_sld.py` (new panel) or `text_edit.py` (edit) |
| Support a new Edit PDF phrase | `pdf_commands.py` |
| Change the drawing style | `renderer.py` (check against `reference_sld/`) |
| Add an engineering check | `validator.py` (+ a fix in `autofix.py`) |
| Read a new drawing layout | `pdf_reader.py` |
| Add a field to the SLD | `schema.py` → `types.ts` → readers → renderer / BOM (see 07-data-model.md) |
| Add an endpoint | `app.py` + `frontend/src/api.ts` + `docs/08-api-reference.md` |
| Change the AI provider | `llm.py` only |
| Change the UI | `frontend/src/App.tsx`, `components/`, `index.css` |

## Biggest files (read these with care)

| File | Lines | Why it is big |
|---|---|---|
| `pdf_editor.py` | ~1,760 | Page geometry, rotation, OCR pages, redaction, versioning |
| `renderer.py` | ~890 | Every symbol and label layout, row wrapping, page sizes |
| `text_sld.py` | ~800 | Prompt and Excel grammar |
| `pdf_reader.py` | ~720 | Grouping words into labels, panels and sections |
| `CompareView.tsx` | ~745 | Upload, viewer, table and chat in one view |
| `PdfViewer.tsx` | ~680 | Custom PDF viewer with zoom tiles and overlays |
