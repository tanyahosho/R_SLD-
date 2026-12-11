"""All LLM calls live here (Ollama, any OpenAI-compatible API, or Gemini). Swap the provider by editing this file only."""
from __future__ import annotations

import json
import os
from typing import Any

from dotenv import load_dotenv
from pydantic import ValidationError

from schema import SLD, options

load_dotenv()

INTENTS = ("create", "edit", "question", "clarify", "unsupported", "greeting", "off_topic")
FALLBACK_REPLY = "I could not understand that. Please add a little more detail."
TEMPERATURE = 0.2

SYSTEM_PROMPT = """You are an electrical SLD assistant for electrical panels.
Classify the user's message into one intent:
create, edit, question, clarify, unsupported, greeting, off_topic.
Always return ONLY JSON: {"intent": ..., "reply": ..., "sld": ...}.
- create: build full SLD JSON matching the schema.
- edit: apply the change to the given current SLD JSON, return the FULL
  updated JSON, keep everything else unchanged.
- question: answer from the given SLD JSON and BOM counts only; sld = null.
- clarify: key info missing -> ask ONE short question; sld = null.
- unsupported: name the unsupported component, list supported types.
- greeting: short intro + 2 example inputs.
- off_topic: politely say you only help with SLD drawings.
Use only allowed enum values. Defaults: incomer poles 4, busbar rating =
incomer rating, CU, neutral HALF, page A4 landscape.
If unsure, use clarify. Always write the reply in English, whatever language the user writes in.

Extra rules:
- Section ids S1, S2...; feeder ids F1, F2... and motor ids M1, M2... unique across the panel.
- Quantity N means N separate feeders/motors.
- One busbar section "BS1" by default; "BS2" only together with a BUS_COUPLER section.
- params only for INCOMER, METERING, BUS_COUPLER, OTHER. OUTGOING uses "feeders", MOTOR_FEEDER uses "motors".
- A panel has 3 parts: Incoming (INCOMER, METERING, BUS_COUPLER), Outgoing (OUTGOING, MOTOR_FEEDER) and one
  OTHER section (enclosure + busduct header) with busbar_section "BS1".
- ct_ratio format "<primary>/5A", default = incomer rating.
- rating_a is the breaker frame (AF); trip_a is the trip setting (AT), default = rating_a.
- feeder "extras" is a list from: ELR, METERING, PROTECTION, LAMPS (empty if not asked for).
- Never invent component types or enum values outside the allowed lists.
- Add only what the user asks for. Incomer extras (mfm, av_meters, lamps, spd, protection) are false
  unless the user asks for them; always write all five explicitly. Feeder/motor "extras" stay empty
  unless asked. Add METERING, BUS_COUPLER or MOTOR_FEEDER sections only if the user asks for them.
- The schema_example shows the JSON shape only. Do not copy its values, sections, loads or extras.
"""

SCHEMA_EXAMPLE = {
    "project": {"name": "str", "drawing_no": "str", "date": "YYYY-MM-DD"},
    "page": {"size": "A4", "orientation": "landscape"},
    "supply": {"source": "TRANSFORMER", "voltage": "415V_3PH"},
    "busbar_sections": [{"id": "BS1", "rating_a": 800, "material": "CU", "neutral": "HALF"}],
    "sections": [
        {"id": "S1", "type": "INCOMER", "name": "Main Incomer", "busbar_section": "BS1",
         "params": {"breaker": "ACB", "rating_a": 800, "trip_a": 800, "poles": 4, "ct_ratio": "800/5A",
                    "mfm": False, "av_meters": False, "lamps": False, "spd": False, "protection": False}},
        {"id": "S2", "type": "METERING", "name": "Metering", "busbar_section": "BS1",
         "params": {"mfm": True, "ammeter": False, "voltmeter": False, "ct_ratio": "800/5A"}},
        {"id": "S3", "type": "OUTGOING", "name": "Lighting Feeders", "busbar_section": "BS1",
         "feeders": [{"id": "F1", "type": "MCCB", "rating_a": 100, "trip_a": 100, "poles": 4, "load_name": "Lighting",
                      "extras": []}]},
        {"id": "S4", "type": "MOTOR_FEEDER", "name": "Pump Starters", "busbar_section": "BS1",
         "motors": [{"id": "M1", "kw": 15, "starter": "STAR_DELTA", "load_name": "Pump"}]},
        {"id": "S5", "type": "BUS_COUPLER", "name": "Bus Coupler", "busbar_section": "BS1",
         "params": {"breaker": "ACB", "rating_a": 800, "poles": 4}},
    ],
}


class LLMUnavailable(RuntimeError):
    """Key/model missing or provider error; message is user-facing."""


def _values(key: str) -> list[Any]:
    return [i["value"] if isinstance(i, dict) else i for i in options()[key]]


def _enums() -> dict[str, Any]:
    return {
        "page.size": _values("page_sizes"), "page.orientation": _values("orientations"),
        "supply.source": _values("supply_sources"), "supply.voltage": _values("voltages"),
        "busbar.material": _values("materials"), "busbar.neutral": _values("neutral_sizes"),
        "section.type": _values("section_types"), "incomer.breaker": _values("incomer_breakers"),
        "feeder.type": _values("feeder_types"), "poles": _values("poles"),
        "motor.starter": _values("starters"), "bus_coupler.breaker": _values("bus_coupler_breakers"),
    }


def _client() -> tuple[Any, str]:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "").strip()
    if not key or key == "your_key_here":
        raise LLMUnavailable("No AI is set up. Prompts and Excel files are read by rules without AI; "
                             "for other wording set OLLAMA_MODEL (free local model) in backend/.env.")
    if not model:
        raise LLMUnavailable("Set GEMINI_MODEL in backend/.env (the name of a Gemini model).")
    from google import genai  # imported lazily so the app runs without a key
    return genai.Client(api_key=key), model


def _ollama(system: str, user: str) -> str:
    """Local open-source model through Ollama (free, no limit, runs on this computer).
    Set OLLAMA_MODEL in backend/.env (for example qwen2.5:7b) after `ollama pull <model>`."""
    import urllib.error
    import urllib.request
    url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
    body = json.dumps({"model": os.getenv("OLLAMA_MODEL", "").strip(), "stream": False, "format": "json",
                       "options": {"temperature": TEMPERATURE},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8")).get("message", {}).get("content", "")
    except urllib.error.HTTPError as exc:
        raise LLMUnavailable(f"The local model answered with an error ({exc.code}). Check OLLAMA_MODEL in backend/.env.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMUnavailable("The local model (Ollama) is not running. Start Ollama, or leave OLLAMA_MODEL empty.") from exc


def _openai_compat(system: str, user: str) -> str:
    """Any OpenAI-compatible chat API (e.g. Alibaba Cloud Model Studio).
    Set AI_API_KEY, AI_BASE_URL and AI_MODEL in backend/.env."""
    import urllib.error
    import urllib.request
    base = os.getenv("AI_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1").strip().rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    if not model:
        raise LLMUnavailable("Set AI_MODEL in backend/.env (the name of the AI model).")
    body = json.dumps({"model": model, "temperature": TEMPERATURE, "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    req = urllib.request.Request(base + "/chat/completions", data=body.encode("utf-8"), headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + os.getenv("AI_API_KEY", "").strip()})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"].get("content") or ""
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise LLMUnavailable("The AI usage limit is reached for now. Try again in a few minutes.") from exc
        if exc.code in (401, 403):
            raise LLMUnavailable("The AI_API_KEY is not valid. Check backend/.env.") from exc
        if exc.code in (400, 404):
            raise LLMUnavailable("The AI_MODEL name or AI_BASE_URL looks wrong. Check backend/.env.") from exc
        raise LLMUnavailable(f"The AI service answered with an error ({exc.code}).") from exc
    except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError, ValueError) as exc:
        raise LLMUnavailable("Could not reach the AI service. Check your internet connection and try again.") from exc


def available() -> bool:
    """True when some AI is set up (local Ollama, an OpenAI-compatible key or a Gemini key).
    The app works without any."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    return (bool(os.getenv("OLLAMA_MODEL", "").strip()) or bool(os.getenv("AI_API_KEY", "").strip())
            or bool(key and key != "your_key_here"))


def _call(system: str, user: str, attachment: tuple[bytes, str] | None = None) -> str:
    """One JSON-mode call. `attachment` = (file bytes, mime type) for a drawing image / PDF.
    Order: local Ollama model (free, no limit), then AI_API_KEY (OpenAI-compatible), then Gemini."""
    if os.getenv("OLLAMA_MODEL", "").strip() and attachment is None:
        return _ollama(system, user)
    if os.getenv("AI_API_KEY", "").strip():
        if attachment is not None:
            raise LLMUnavailable("The AI model set in backend/.env cannot read drawing images.")
        return _openai_compat(system, user)
    from google.genai import types
    client, model = _client()
    contents: Any = user
    if attachment is not None:
        contents = [types.Part.from_bytes(data=attachment[0], mime_type=attachment[1]), user]
    try:
        resp = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system, response_mime_type="application/json", temperature=TEMPERATURE),
        )
    except Exception as exc:  # provider errors: quota, network, bad model name
        msg = str(exc)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
            raise LLMUnavailable("The Gemini free limit is used up for now. Try again in a few minutes.") from exc
        if "404" in msg or "not found" in msg.lower():
            raise LLMUnavailable("The GEMINI_MODEL name looks wrong. Check backend/.env.") from exc
        if "API key" in msg or "403" in msg or "401" in msg:
            raise LLMUnavailable("The GEMINI_API_KEY is not valid. Check backend/.env.") from exc
        raise LLMUnavailable("Could not reach the AI service. Check your internet connection and try again.") from exc
    return resp.text or ""


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("no JSON object found")
    return data


INCOMER_EXTRAS = ("mfm", "av_meters", "lamps", "spd", "protection")


def _default_extras_off(sld: Any) -> None:
    """Quick mode: an incomer extra the model left out means "not asked", so set it off.
    The schema defaults them to True for the guided wizard, which asks about each one."""
    if not isinstance(sld, dict):
        return
    for sec in sld.get("sections") or []:
        if isinstance(sec, dict) and sec.get("type") == "INCOMER":
            params = sec.setdefault("params", {})
            if isinstance(params, dict):
                for key in INCOMER_EXTRAS:
                    params.setdefault(key, False)


def chat(message: str, current: SLD | None, counts: dict[str, Any] | None) -> dict[str, Any]:
    """Classify + act on one user message. Returns {intent, reply, sld: SLD | None}."""
    context = {
        "schema_example": SCHEMA_EXAMPLE,
        "allowed_values": _enums(),
        "current_sld": current.model_dump() if current else None,
        "bom_counts": counts,
        "user_message": message,
    }
    prompt = json.dumps(context, ensure_ascii=False)
    raw = _call(SYSTEM_PROMPT, prompt)
    for attempt in range(2):
        try:
            data = _parse_json(raw)
            intent = data.get("intent")
            if intent not in INTENTS:
                raise ValueError(f"intent '{intent}' is not allowed")
            sld = None
            if intent in ("create", "edit"):
                if not data.get("sld"):
                    raise ValueError("sld is missing for create/edit")
                if intent == "create":
                    _default_extras_off(data["sld"])
                sld = SLD.model_validate(data["sld"])
            return {"intent": intent, "reply": str(data.get("reply") or ""), "sld": sld}
        except (ValueError, ValidationError) as err:
            if attempt == 1:
                break
            fix = (f"Your previous output was invalid:\n{err}\n\nPrevious output:\n{raw[:4000]}\n\n"
                   f"Return corrected JSON only for the same request:\n{prompt}")
            raw = _call(SYSTEM_PROMPT, fix)
    return {"intent": "clarify", "reply": FALLBACK_REPLY, "sld": None}


NORMALIZE_PROMPT = """You convert one free-text wizard answer into a single value.
The user may write the value in words (e.g. "eight hundred amps" -> 800).
Return ONLY JSON: {"value": <value or null>}.
If the field has allowed values, the value MUST be one of them, else null.
Numbers must be plain numbers (no units). Return null if you are not sure."""


def normalize_field(question: str, input_kind: str, allowed: list[Any], text: str) -> Any | None:
    """LLM normalises a single typed answer; None if it can't."""
    payload = json.dumps({"question": question, "input": input_kind, "allowed": allowed or None, "text": text},
                         ensure_ascii=False)
    try:
        data = _parse_json(_call(NORMALIZE_PROMPT, payload))
    except (ValueError, json.JSONDecodeError):
        return None
    value = data.get("value")
    if allowed and isinstance(value, list):
        return value if all(v in allowed for v in value) else None
    if allowed and value not in allowed:
        return None
    return value


# ------------------------------------------------------------------ compare SLDs

READ_DRAWING_PROMPT = """You read an uploaded electrical panel single line diagram (image or PDF) and
write it as SLD JSON in the shape of schema_example.
Return ONLY JSON: {"ok": true|false, "reason": "...", "sld": {...} | null}.
- ok=false (sld=null) only if the file is clearly not an electrical SLD / panel drawing.
- Read what is drawn: incomers (breaker type, AF rating, AT trip, poles, CT ratio, meters, lamps, SPD,
  protection relay), metering, bus couplers, outgoing feeders (type, rating, poles, load name, extras),
  motor starters (kW, starter type), busbar rating and material, supply and voltage.
- Repeated identical feeders are separate feeders with unique ids (F1, F2 ...).
- project.name = title in the title block if visible, else the file name; project.drawing_no = the drawing
  number in the title block if visible, else "".
- Use only allowed_values. If a value is not readable, use the defaults: poles 4, busbar rating =
  incomer rating, CU, neutral HALF, page A4 landscape, supply TRANSFORMER 415V_3PH.
- Incomer extras (mfm, av_meters, lamps, spd, protection) are true only if drawn; write all five.
- Add one OTHER section (id after the last section, busbar_section "BS1", params {}).
- Section ids S1, S2...; feeder ids F1...; motor ids M1... unique across the panel.
- The schema_example shows the JSON shape only. Do not copy its values."""


def read_drawing(data: bytes, mime: str, file_name: str) -> SLD | None:
    """Drawing image / PDF -> SLD (None if it is not an SLD or cannot be read)."""
    prompt = json.dumps({"schema_example": SCHEMA_EXAMPLE, "allowed_values": _enums(), "file_name": file_name},
                        ensure_ascii=False)
    raw = _call(READ_DRAWING_PROMPT, prompt, (data, mime))
    for attempt in range(2):
        try:
            out = _parse_json(raw)
            if not out.get("ok") or not out.get("sld"):
                return None
            _default_extras_off(out["sld"])
            return SLD.model_validate(out["sld"])
        except (ValueError, ValidationError) as err:
            if attempt == 1:
                break
            fix = (f"Your previous output was invalid:\n{err}\n\nPrevious output:\n{raw[:4000]}\n\n"
                   f"Read the same drawing again and return corrected JSON only:\n{prompt}")
            raw = _call(READ_DRAWING_PROMPT, fix, (data, mime))
    return None


COMPARE_PROMPT = """You help an engineer compare several electrical panel SLDs and their BOMs.
You get: the SLD names (SLD 1, SLD 2 ...), a summary of each, the BOM rows that differ (qty per SLD in
the same order, status "qty" = in all SLDs with different quantities, "only" = missing from some), the
number of identical rows, and the full SLD JSON of each.
Answer the user's question from this data only. Never invent components, ratings or quantities.
Refer to drawings as "SLD 1 (name)" etc. Keep answers short and clear; use "- " bullet lines for lists.
If the question is not about these SLDs, say you only help with comparing the uploaded SLDs.
Always write in English, whatever language the user writes in.
Return ONLY JSON: {"reply": "..."}."""


def compare_chat(message: str, context: dict[str, Any], past: list[dict[str, str]]) -> str:
    payload = json.dumps({"comparison": context, "previous_messages": past[-8:], "user_message": message},
                         ensure_ascii=False)
    raw = _call(COMPARE_PROMPT, payload)
    try:
        reply = _parse_json(raw).get("reply")
    except (ValueError, json.JSONDecodeError):
        return raw.strip() or FALLBACK_REPLY
    return str(reply or FALLBACK_REPLY)


# ------------------------------------------------------------------ edit an uploaded PDF

PDF_COMMAND_PROMPT = """You turn one request to edit an electrical SLD drawing (PDF) into ONE edit command.
Return ONLY JSON: {"action": ..., "target": {...} | null, "new": {...} | null, "page": <int> | null, "side": ...}.
- action: "remove" | "replace" | "add" | "add_text" | "erase_area".
- target = what to find on the drawing; new = what it becomes (replace) or what to add (add / add_text).
- A target or new is {"kind": "symbol", "text": <symbol key>} for a meter/device from symbol_keys,
  else {"kind": "text", "text": <the exact text as written on the drawing, e.g. "630A" or "SPARE">}.
- add: target = the thing to place it next to (null if the user selected a spot); side = "right" | "left" |
  "above" | "below" | "auto".
- add_text / erase_area need a selected area (has_selection); if there is none, still return the command.
- page = page number only if the user names one.
- If the request is not an edit of the drawing, return {"action": "none"}."""


def pdf_command(prompt: str, symbol_keys: list[dict[str, Any]], has_selection: bool) -> dict[str, Any]:
    payload = json.dumps({"request": prompt, "symbol_keys": symbol_keys, "has_selection": has_selection},
                         ensure_ascii=False)
    try:
        return _parse_json(_call(PDF_COMMAND_PROMPT, payload))
    except (ValueError, json.JSONDecodeError):
        return {"action": "none"}
