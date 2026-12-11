# 2. Getting started

## Requirements

| Tool | Version | Notes |
|---|---|---|
| Python | 3.14 (3.12+ should work) | Backend |
| Node.js | 20+ | Frontend build and dev server |
| Git | any | |
| Ollama | optional | Free local AI fallback, see below |

Windows commands are shown (the team uses Windows). On macOS or Linux, use `.venv/bin/python` instead of
`.venv\Scripts\python`.

## First-time setup

```powershell
# 1. Backend
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env        # optional, only for the AI fallback

# 2. Frontend
cd ..\frontend
npm install
```

**No key is needed.** Prompt and Excel generation, prompt edits, drawing, BOM, Compare and Edit PDF all work
without AI. `.env` is only for the optional AI fallback (see [09-configuration.md](09-configuration.md#env)).

## Run in development (two terminals)

```powershell
# terminal 1: backend on :8000 (reloads when a .py file changes)
cd backend
.venv\Scripts\python -m uvicorn app:app --reload --port 8000

# terminal 2: frontend on :5180 (reloads on save)
cd frontend
npm run dev
```

Open **http://localhost:5180**. Vite forwards `/api` and `/files` to the backend
(see `frontend/vite.config.ts`).

```mermaid
flowchart LR
    A["Your browser"] --> B["Frontend<br/>localhost:5180"]
    B -->|"sends /api calls to"| C["Backend<br/>localhost:8000"]
```

**In short:** You open the frontend; it passes every data request on to the backend.

## Run as one server (like production)

```powershell
cd frontend; npm run build                       # builds into frontend/dist
cd ..\backend; .venv\Scripts\python -m uvicorn app:app --port 8000
```

Open **http://localhost:8000**. FastAPI serves the built frontend and the API from one port.

## Run the checks

Run these before every commit or push:

```powershell
cd backend
.venv\Scripts\python -m tests.test_flow        # wizard, BOM, generate, edit flows
.venv\Scripts\python -m tests.test_registry    # components.yaml rules
.venv\Scripts\python registry.py validate      # components.yaml is valid

cd ..\frontend
npm run build                                  # TypeScript check + build
npm run lint
```

## Your first 30 minutes

1. Run the app and click **Generate SLD**. Paste the sample prompt from the [main README](../README.md) and look at
   the drawing, BOM and Excel file.
2. Type `change F2 to 200A` and watch the drawing update.
3. Open `backend/tests/sample_sld.json`. This is what every input becomes (see [07-data-model.md](07-data-model.md)).
4. Read `backend/app.py`, function `chat()`. It shows the "rules first, AI fallback" flow in about 60 lines.
5. Run `.venv\Scripts\python registry.py check "250AF/ 200AT TPN MCCB"` to see how a label is recognised.

## Where files go at runtime

| Folder | What | Kept |
|---|---|---|
| `backend/output/` | Generated JPG, PDF and Excel files (served at `/files/...`) | Forever, never cleaned (see FAQ) |
| `backend/history/` | Saved chats, one JSON per chat | Until deleted in the UI |
| `backend/pdf_edits/` | Edit PDF uploads and versions | 7 days |
| `backend/logs/unrecognized.jsonl` | Labels the app could not recognise | Forever (review it regularly) |

All four folders are in `.gitignore`. Never commit them.

## Common problems

| Problem | Fix |
|---|---|
| The frontend shows network errors | The backend isn't running on :8000 |
| The server stops at start-up with a YAML message | `components.yaml` has a mistake; the message names it. Run `registry.py validate` |
| A YAML change has no effect | `--reload` only watches `.py` files. Restart, or `POST /api/registry/reload` |
| A scanned PDF is slow the first time | OCR takes up to a minute per page; it is cached after that |
| "Ask the AI" replies say AI is not set up | Expected without `.env`. The rules still work |
