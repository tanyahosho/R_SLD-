"""Saved chats: one JSON file per chat in backend/history/, so a user can reopen it later.

The frontend owns the chat content (messages, wizard state, last result); this module only
stores and lists it. There is no login, so everyone who can open the app sees the same list.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

HISTORY_DIR = Path(__file__).parent / "history"
ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_BYTES = 25_000_000  # a chat with an Excel BOM keeps every panel's rows and drawing
MAX_TITLE = 120


class HistoryError(ValueError):
    """Bad id or too-large chat; message is user-facing."""


def _path(chat_id: str) -> Path:
    if not ID_RE.match(chat_id):
        raise HistoryError("The chat id is not valid.")
    return HISTORY_DIR / f"{chat_id}.json"


def save(chat_id: str, data: dict[str, Any]) -> dict[str, Any]:
    path = _path(chat_id)
    data = {**data, "id": chat_id, "title": str(data.get("title") or "Untitled")[:MAX_TITLE],
            "updated": datetime.now().isoformat(timespec="seconds")}
    text = json.dumps(data, ensure_ascii=False)
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise HistoryError("This chat is too large to save.")
    HISTORY_DIR.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)  # atomic, so a half-written file is never read
    return summary(data)


def load(chat_id: str) -> dict[str, Any] | None:
    path = _path(chat_id)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def delete(chat_id: str) -> bool:
    path = _path(chat_id)
    if not path.exists():
        return False
    path.unlink()
    return True


def summary(data: dict[str, Any]) -> dict[str, Any]:
    result = data.get("result") or {}
    sld = result.get("sld") if isinstance(result, dict) and result.get("ok") else None
    drawing_no = (sld or {}).get("project", {}).get("drawing_no") if isinstance(sld, dict) else None
    excel = data.get("excel")
    excel_file = excel.get("file") if isinstance(excel, dict) else None
    return {"id": data.get("id"), "title": data.get("title"), "mode": data.get("mode"),
            "updated": data.get("updated"), "drawing_no": drawing_no, "excel_file": excel_file or None}


def list_all() -> list[dict[str, Any]]:
    if not HISTORY_DIR.exists():
        return []
    out = []
    for path in HISTORY_DIR.glob("*.json"):
        try:
            out.append(summary(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue  # skip a damaged file instead of breaking the whole list
    return sorted(out, key=lambda s: s.get("updated") or "", reverse=True)
