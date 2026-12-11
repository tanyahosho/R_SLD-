# 10. Roadmap: what can be built next

These are **proposals**, not commitments. Priorities still need to be agreed by the team (see the
[open questions](11-faq.md#open-questions)). Each item shows why it matters.


```mermaid
flowchart LR
    N["Now<br/>git, tests, cleanup"] --> X["Next<br/>login, hosting,<br/>real Other tables"]
    X --> L["Later<br/>CAD export, prices,<br/>database"]
```

**In short:** Clean up first, then get ready for production, then add bigger features.

## Now: cleanup and team readiness

| Item | Why |
|---|---|
| **Put the project in git** and push it to a shared repo | History, review, rollback. `components.yaml` is now critical |
| **CI on every pull request**: `tests.test_flow`, `tests.test_registry`, `registry.py validate`, `npm run build`, `npm run lint` | Catch breaks before merge |
| **Remove `schemdraw`** from `requirements.txt` | Installed but never imported |
| **Clean old files in `backend/output/`** (for example older than 7 days, like `pdf_edits/`) | The folder only grows |
| **Move to pytest** with one command for all tests | Tests are run as scripts now; pytest gives reports and CI integration |
| **Accuracy test set**: 20–30 real drawings with checked correct BOMs | Today there is no measured accuracy % |
| **Remove the unused guided-wizard UI code** (or bring it back) | Hidden in the UI, but its code remains |

## Next: production

| Item | Why |
|---|---|
| **Login** (company SSO or simple accounts) + **per-user history** | No auth today; everyone sees every chat |
| **Replace the provisional "Other" logic** with the iSLD tables | `other.py` numbers are placeholders |
| **Docker image + hosting** (one container: FastAPI serving the built frontend) | Easy, repeatable deployment |
| **HTTPS + reverse proxy** (nginx / IIS) | Security |
| **Admin page for unknown labels**: "add as alias" button from `unrecognized.jsonl` | Faster accuracy improvements, no YAML editing needed |
| **Logging and monitoring** (request logs, errors) | Know when something fails in production |
| **Decide on the PyMuPDF license** (AGPL) if the app goes outside the company | Legal |

## Later: bigger features

| Item | Why |
|---|---|
| **DXF / AutoCAD export** of the generated SLD | Engineers can continue in CAD |
| **Read drawings without text labels** (symbol shapes): OpenCV template matching or a small YOLO model trained on our symbols | Some drawings have only symbols |
| **Database (SQLite, then PostgreSQL)** for history, rules and users | Needed for several servers or non-developer rule editing |
| **Shared storage** for `output/`, `history/`, `pdf_edits/` | Needed to run more than one server |
| **Prices in the BOM** (rate list per item, totals) | Quotes straight from the app |
| **More symbols** from the legend (`symbol_legend.yaml` items with `in_app: no`, for example MCCB tap-off) | Cover more consultant drawings |
| **Multi-page / multi-panel generation** in one PDF set | Full project drawing sets |
| **Compare with revision clouds** on the drawings themselves | See differences visually |
| **Undo / version history for Generate** (like Edit PDF has) | Go back to an earlier drawing |

## Not planned

| Item | Why |
|---|---|
| Paid AI as a requirement | Free and open source only; AI stays an optional fallback |
| Rewrite the backend in .NET / Node | Python has the strongest free PDF, OCR and drawing libraries (see [FAQ](11-faq.md)) |
