"""Guided wizard as a deterministic state machine (no LLM).

The whole wizard state is a plain JSON dict that the frontend sends back on every
answer, so the server keeps no session. "Back" = frontend restores the previous state.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from schema import CT_RATIO_RE, clean_custom, enum_values, is_open_enum, options, rules, templates

DONE = "__done__"
MORE = "__more__"
CLOSE = "__close__"

# Global questions, asked in order before the section loop.
GLOBAL_STEPS: list[dict[str, Any]] = [
    {"id": "mode", "ask": "Hello! How do you want to build the panel SLD?", "input": "single",
     "options": [{"value": "guided", "label": "🧭 Step by step"}, {"value": "quick", "label": "✍️ One line"}]},
    {"id": "project_name", "ask": "What is the project name?", "input": "text", "skip": True, "custom": True},
    {"id": "page_size", "ask": "Which page size for the drawing?", "input": "single", "options": "page_sizes", "default": "A4"},
    {"id": "orientation", "ask": "Page orientation?", "input": "single", "options": "orientations", "default": "landscape"},
    {"id": "source", "ask": "Where does the supply come from?", "input": "single", "options": "supply_sources"},
    {"id": "voltage", "ask": "Supply voltage?", "input": "single", "options": "voltages", "default": "415V_3PH"},
    {"id": "busbar_count", "ask": "How many busbar sections?", "input": "single", "options": "busbar_counts", "default": 1},
    {"id": "busbar_rating", "ask": "Busbar rating (A)?", "input": "number", "options": "busbar_ratings", "custom": True},
    {"id": "material", "ask": "Busbar material?", "input": "single", "options": "materials", "default": "CU"},
    {"id": "neutral", "ask": "Neutral busbar size?", "input": "single", "options": "neutral_sizes", "default": "HALF"},
]


class AnswerError(ValueError):
    """Answer doesn't fit the step; message is shown to the user."""


def new_state() -> dict[str, Any]:
    return {"answers": {}, "sections": [], "draft": None, "done": False, "n": 0}


# ------------------------------------------------------------------ options

def _opts(spec: Any, ctx: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Resolve an options spec (yaml key, dotted key with {ctx}, or inline list) to chips."""
    if spec is None:
        return []
    if isinstance(spec, list):
        items = spec
    else:
        key = spec.format(**(ctx or {}))
        node: Any = options()
        for part in key.split("."):
            # A typed feeder type (e.g. ELCB) has no rating chips: just type the number
            if not isinstance(node, dict) or part not in node:
                return []
            node = node[part]
        items = node
    out = []
    for it in items:
        if isinstance(it, dict):
            out.append({"value": it["value"], "label": it["label"]})
        else:
            out.append({"value": it, "label": f"{it:g}" if isinstance(it, float) else str(it)})
    return out


def _incomer_rating(state: dict[str, Any]) -> int:
    for s in state["sections"]:
        if s["type"] == "INCOMER":
            return int(s["params"]["rating_a"])
    return int(state["answers"].get("busbar_rating") or 0)


def _fill(text: Any, ctx: dict[str, Any]) -> Any:
    return text.format(**ctx) if isinstance(text, str) and "{" in text else text


# ------------------------------------------------------------------ next step

def _step(q: dict[str, Any], sid: str, state: dict[str, Any], ctx: dict[str, Any], section: str | None = None) -> dict[str, Any]:
    default = _fill(q.get("default"), ctx)
    spec = q.get("options")
    is_open = q["input"] == "single" and isinstance(spec, str) and is_open_enum(spec)
    opts = _opts(spec, ctx)
    if q.get("same_as") and ctx.get(q["same_as"]):
        # e.g. trip AT: one chip "Same as frame (250A)", or type another value
        v = ctx[q["same_as"]]
        opts, default = [{"value": v, "label": f"Same as frame ({v}A)"}], v
    return {
        "id": sid,
        "question": q["ask"],
        "input": q["input"],
        "options": opts,
        "default": default,
        "open": is_open,
        "custom": bool(q.get("custom")) or is_open or q["input"] in ("number", "text"),
        "skip": bool(q.get("skip")),
        "section": section,
    }


def _draft_ctx(state: dict[str, Any]) -> dict[str, Any]:
    d = state["draft"] or {}
    params = d.get("params", {})
    rating = params.get("rating_a") or _incomer_rating(state)
    # The feeder's own rating (if already answered) wins over the incomer's
    return {"rating_a": rating, **params, **d.get("group", {})}


def _pending_questions(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Template questions not yet answered in the current draft."""
    d = state["draft"]
    tmpl = templates()[d["type"]]
    bag = d["group"] if d["type"] in ("OUTGOING", "MOTOR_FEEDER") else d["params"]
    return [q for q in tmpl["questions"] if q["id"] not in bag and _when_ok(q, bag)
            # a pick-any question with nothing to pick (e.g. no component added yet) is not asked
            and not (q["input"] == "multi" and not _opts(q.get("options")))]


def _when_ok(q: dict[str, Any], bag: dict[str, Any]) -> bool:
    """`when: {type: [MCCB]}` -> ask only if those earlier answers match."""
    return all(bag.get(k) in vals for k, vals in (q.get("when") or {}).items())


def _kinds(state: dict[str, Any], group: str) -> list[str]:
    """Section types the user can still add inside a panel section (Incoming / Outgoing / Other)."""
    secs = state["sections"]
    two_bus = state["answers"].get("busbar_count") == 2
    kinds = next(g["kinds"] for g in options()["panel_sections"] if g["value"] == group)
    out = []
    for k in kinds:
        if k == "BUS_COUPLER" and (not two_bus or any(s["type"] == "BUS_COUPLER" for s in secs)):
            continue
        if k == "OTHER" and any(s["type"] == "OTHER" for s in secs):
            continue
        out.append(k)
    return out


def _section_menu(state: dict[str, Any]) -> dict[str, Any]:
    """Every panel has 3 sections: Incoming, Outgoing, Other (as in iSLD)."""
    secs = state["sections"]
    has_inc = any(s["type"] == "INCOMER" for s in secs)
    has_out = any(s["type"] in ("OUTGOING", "MOTOR_FEEDER") for s in secs)
    chips = []
    for g in options()["panel_sections"]:
        if not _kinds(state, g["value"]):
            continue
        chip = {"value": g["value"], "label": g["label"]}
        if (g["value"] == "INCOMING" and not has_inc) or (g["value"] == "OUTGOING" and has_inc and not has_out):
            chip["recommended"] = True
        chips.append(chip)
    if secs:
        chips.append({"value": DONE, "label": "✅ Done"})
    ask = "Which section first? Start with Incoming." if not secs else "Which section next? (Incoming, Outgoing or Other)"
    return {"id": "section_type", "question": ask, "input": "single", "options": chips,
            "default": None, "custom": False, "skip": False, "section": None}


def _kind_step(state: dict[str, Any]) -> dict[str, Any]:
    group = state["pending_group"]
    label = next(g["label"] for g in options()["panel_sections"] if g["value"] == group)
    chips = [o for o in _opts("section_types") if o["value"] in _kinds(state, group)]
    ask = "What do you want to add to Incoming?" if group == "INCOMING" else "What kind of outgoing ways?"
    return {"id": "section_kind", "question": ask, "input": "single", "options": chips,
            "default": chips[0]["value"], "custom": False, "skip": False, "section": label}


def _new_draft(state: dict[str, Any], stype: str) -> None:
    n = len(state["sections"]) + 1
    state["draft"] = {"id": f"S{n}", "type": stype, "params": {}, "groups": [], "group": {},
                      "busbar_section": None, "ask_more": False}
    _maybe_close(state)


def next_step(state: dict[str, Any]) -> dict[str, Any]:
    """The next question for this state (with progress), or a review/quick marker."""
    ans = state["answers"]
    step: dict[str, Any] | None = None
    for g in GLOBAL_STEPS:
        if g["id"] not in ans:
            step = _step(g, g["id"], state, {})
            break
    if step is None and state.get("pending_group"):
        step = _kind_step(state)
    if step is None and ans.get("mode") == "quick":
        step = {"id": "quick", "question": "Describe the panel in one line.", "input": "quick"}
    if step is None and state["draft"] is not None:
        d = state["draft"]
        ctx = _draft_ctx(state)
        label = f"{d['id']} – {templates()[d['type']]['default_name']}"
        # A closed feeder/motor loop only waits for its busbar now
        pend = [] if d.get("closed") else _pending_questions(state)
        if d.get("ask_more"):
            noun = "feeder" if d["type"] == "OUTGOING" else "motor"
            step = {"id": "more", "question": f"Add another {noun} to this section?", "input": "single",
                    "options": [{"value": MORE, "label": f"➕ Add {noun}"}, {"value": CLOSE, "label": "✅ Section complete"}],
                    "default": None, "custom": False, "skip": False, "section": label}
        elif pend:
            q = pend[0]
            step = _step(q, f"sec.{q['id']}", state, ctx, label)
        else:
            step = {"id": "busbar_section", "question": "Which busbar is this section on?", "input": "single",
                    "options": [{"value": b, "label": b} for b in ("BS1", "BS2")],
                    "default": "BS1", "custom": False, "skip": False, "section": label}
    if step is None:
        step = {"id": "review", "question": "The panel is ready. Review it, then generate the SLD."} if state["done"] \
            else _section_menu(state)
    step["index"], step["total"] = _progress(state)
    return step


def _progress(state: dict[str, Any]) -> tuple[int, int]:
    done = state["n"]
    remaining = sum(1 for g in GLOBAL_STEPS if g["id"] not in state["answers"])
    if state["draft"] is not None:
        remaining += len(_pending_questions(state)) + 1
    remaining += 0 if state["done"] else (2 if any(s["type"] == "OTHER" for s in state["sections"]) else 5)
    return done + 1, done + max(1, remaining)


# ------------------------------------------------------------------ answers

def _coerce(step: dict[str, Any], value: Any) -> Any:
    """Check and convert an answer for a step."""
    kind = step["input"]
    allowed = [o["value"] for o in step.get("options", [])]
    if kind == "single":
        if value not in allowed and step.get("open") and isinstance(value, str) and clean_custom(value):
            return clean_custom(value)
        if value not in allowed:
            raise AnswerError("That option is not in the list. Pick one of the chips.")
        return value
    if kind == "multi":
        vals = value if isinstance(value, list) else ([] if value in (None, "") else [value])
        bad = [v for v in vals if v not in allowed]
        if bad:
            raise AnswerError("That option is not in the list. Pick from the chips.")
        return [v for v in allowed if v in vals]
    if kind == "number":
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise AnswerError("Enter a number, for example 800.") from None
        if num <= 0:
            raise AnswerError("The value must be more than 0.")
        field = step["id"].split(".")[-1]
        if field == "kw":
            return round(num, 2)
        if field == "quantity" and num > options()["limits"]["max_devices_per_section"]:
            raise AnswerError(f"You can add up to {options()['limits']['max_devices_per_section']} at a time.")
        return int(round(num))
    if kind == "text":
        text = str(value or "").strip()
        if not text and not step.get("skip"):
            raise AnswerError("Type an answer or pick a chip.")
        if step["id"] == "sec.ct_ratio":
            m = re.match(r"^\s*(\d+)\s*/\s*(1|5)\s*a?\s*$", text, re.I)
            if not m:
                raise AnswerError("Enter the CT ratio like this: 800/5A")
            text = f"{m.group(1)}/{m.group(2)}A"
            if not CT_RATIO_RE.match(text):
                raise AnswerError("Enter the CT ratio like this: 800/5A")
        return text[:60]
    raise AnswerError("This step does not take an answer.")


def apply_answer(state: dict[str, Any], step_id: str, value: Any) -> dict[str, Any]:
    """Return a new state with the answer applied. Raises AnswerError."""
    state = copy.deepcopy(state)
    step = next_step(state)
    if step["id"] != step_id:
        raise AnswerError("This question is no longer active. Refresh the page.")
    if step_id in {g["id"] for g in GLOBAL_STEPS}:
        if step_id == "project_name" and (value is None or value == ""):
            state["answers"][step_id] = ""
        else:
            state["answers"][step_id] = _coerce(step, value)
    elif step_id == "section_type":
        value = _coerce(step, value)
        if value == DONE:
            if any(s["type"] == "OTHER" for s in state["sections"]):
                state["done"] = True
            else:
                _new_draft(state, "OTHER")  # every panel has an Other section
        else:
            kinds = _kinds(state, value)
            if len(kinds) == 1:
                _new_draft(state, kinds[0])
            else:
                state["pending_group"] = value
    elif step_id == "section_kind":
        value = _coerce(step, value)
        state["pending_group"] = None
        _new_draft(state, value)
    elif step_id == "more":
        value = _coerce(step, value)
        state["draft"]["ask_more"] = False
        if value == CLOSE:
            state["draft"]["closed"] = True
        _maybe_close(state)
    elif step_id == "busbar_section":
        state["draft"]["busbar_section"] = _coerce(step, value)
        _maybe_close(state)
    elif step_id.startswith("sec."):
        field = step_id[4:]
        d = state["draft"]
        val = _coerce(step, value)
        if d["type"] in ("OUTGOING", "MOTOR_FEEDER"):
            d["group"][field] = val
            if not _pending_questions(state):
                d["groups"].append(d["group"])
                d["group"] = {}
                d["ask_more"] = True
        else:
            d["params"][field] = val
            _maybe_close(state)
    else:
        raise AnswerError("This step does not take an answer.")
    state["n"] += 1
    return state


def _maybe_close(state: dict[str, Any]) -> None:
    """Move a finished draft into sections."""
    d = state["draft"]
    loop = d["type"] in ("OUTGOING", "MOTOR_FEEDER")
    if loop and not d.get("closed"):
        return
    if not loop and _pending_questions(state):
        return
    if d["type"] in ("BUS_COUPLER", "OTHER"):
        d["busbar_section"] = "BS1"
    if state["answers"].get("busbar_count") != 2:
        d["busbar_section"] = "BS1"
    if d["busbar_section"] is None:
        return
    state["sections"].append({k: d[k] for k in ("id", "type", "params", "groups", "busbar_section")})
    state["draft"] = None


# ------------------------------------------------------------------ helpers for free text

YES = {"yes", "y", "true", "yeah"}
NO = {"no", "n", "false", "none"}


def normalize_local(step: dict[str, Any], text: str) -> Any | None:
    """Cheap parse of typed text; None means 'ask the LLM'."""
    t = text.strip().lower()
    if step["input"] == "number":
        m = re.search(r"\d+(\.\d+)?", t.replace(",", ""))
        return float(m.group()) if m else None
    if step["input"] == "multi":
        if t in NO or t in ("", "nothing", "none of these"):
            return []
        picked = []
        for part in re.split(r"[,+/&]| and ", t):
            part = part.strip()
            hit = next((o["value"] for o in step.get("options", [])
                        if part and (part == str(o["value"]).lower() or part in str(o["label"]).lower())), None)
            if hit is None:
                return None
            picked.append(hit)
        return picked
    if step["input"] == "single":
        for o in step.get("options", []):
            if t in (str(o["value"]).lower(), str(o["label"]).lower()):
                return o["value"]
        vals = [o["value"] for o in step.get("options", [])]
        if True in vals and t in YES:
            return True
        if False in vals and t in NO:
            return False
        # Open lists take the typed name as-is (no LLM guess that could pick a wrong chip)
        if step.get("open") and clean_custom(text):
            return clean_custom(text)
        return None
    return text.strip()


def allowed_for(step: dict[str, Any]) -> list[Any]:
    return [o["value"] for o in step.get("options", [])]


def section_choices() -> dict[str, Any]:
    """Options + templates the review editor needs."""
    return {"options": options(), "templates": templates(), "starters": enum_values("starters"),
            "auto_dol_max_kw": rules()["motor"]["auto_dol_max_kw"]}
