# 8. API reference

All routes are in `backend/app.py`. Base URL: `http://localhost:8000`. Every body is JSON; files are sent as
**base64** inside JSON (no multipart).

> **Live docs:** with the backend running, open **http://localhost:8000/docs** (FastAPI's interactive Swagger page)
> to see every request model and try calls.

Errors come back as HTTP 400 with `{"detail": "<readable message>"}`. Generate calls never return a bare 500: a
crash becomes `ok: false` with the reason.

## Config

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/config` | Options for the UI (enums, chips, limits) from `options.yaml` |

## Generate and chat

| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/api/chat` | `{message, sld?}` | `{intent: create / edit / clarify, reply, result, read?}`. Prompt to new SLD, or edit of the current SLD |
| POST | `/api/generate` | `{sld}` | Generate result (see [07-data-model.md](07-data-model.md#the-generate-result-what-the-frontend-receives)) |
| POST | `/api/generate/excel` | `{name, data (base64), page}` | One SLD per panel in the file; the first one is generated. Max 20 MB |
| POST | `/api/generate/set` | `{slds: [...], page, name}` | All panels in one multi-page PDF (small panels share a sheet) + one BOM Excel. Panels with errors are skipped and listed. Page `AUTO`: every panel on one A0 sheet |

## Wizard / Edit components

The wizard state is a JSON dict kept by the frontend and sent back on every call (no server session).

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/wizard/start` | New empty wizard state + first step |
| POST | `/api/wizard/answer` | Apply a chip answer, return the next step |
| POST | `/api/wizard/text` | Apply a typed answer (local parse first, AI only for that field if needed) |
| POST | `/api/wizard/step` | Next step for a state edited in the browser (review edits, add section) |
| POST | `/api/wizard/from_sld` | Open an existing SLD as editable sections (Edit components / Edit SLD) |
| POST | `/api/wizard/check` | Validate before generating: `{errors, warnings, suggestion}` |
| POST | `/api/wizard/build` | State to SLD, then generate |

## Compare

| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/api/compare/read` | `{name, mime, data (base64)}` | `{items: [...]}`: one entry per panel found (SLD, BOM, notes, region on the page) |
| POST | `/api/compare` | `{items: [{sld_index, name, sld, source}]}` | `{items, table}`: side-by-side comparison. At least 2 SLDs |
| POST | `/api/compare/chat` | `{message, items, past}` | `{reply, tone}`: AI answer about the comparison (needs AI configured) |

## History

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/history` | List saved chats (summaries) |
| GET | `/api/history/{chat_id}` | One saved chat |
| PUT | `/api/history/{chat_id}` | Save or replace `{title, mode, data}` |
| DELETE | `/api/history/{chat_id}` | Delete |

## Edit PDF

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/pdf/open` | Upload a PDF / PNG / JPG; returns `doc_id`, pages. Starts OCR in the background if needed |
| GET | `/api/pdf/symbols` | Symbols that can be added |
| GET | `/api/pdf/{doc_id}` | Document info: pages, versions, current version |
| GET | `/api/pdf/{doc_id}/file?v=` | The PDF of a version (for the viewer) |
| GET | `/api/pdf/{doc_id}/download` | Download the current version |
| POST | `/api/pdf/{doc_id}/plan` | `{prompt, selection?, page?}`: a preview of the changes (nothing written yet) |
| POST | `/api/pdf/{doc_id}/apply` | `{plan_id, ids, prompt}`: apply the chosen changes, making a new version |
| POST | `/api/pdf/{doc_id}/undo` | Back one version |
| POST | `/api/pdf/{doc_id}/redo` | Forward one version |
| POST | `/api/pdf/{doc_id}/goto` | `{version}`: jump to any version |

## Component registry

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/registry` | Every component with its words and symbol |
| GET | `/api/registry/unrecognized` | Labels nothing matched (newest first) |
| POST | `/api/registry/reload` | Reload `components.yaml`. A file with a mistake is refused and the old one stays |

## Static files

| Path | Serves |
|---|---|
| `/files/*` | Generated drawings and Excel files from `backend/output/` |
| `/assets/*`, `/*` | The built frontend (`frontend/dist`), only if it exists |

## Security notes

- **No authentication** on any route. Anyone who can reach the server can use every endpoint and see every saved
  chat. Run it only on a trusted network until login is added (see [roadmap](10-roadmap.md)).
- Input limits: prompts up to `limits.max_input_chars` (7,000) characters, Excel files up to 20 MB.
