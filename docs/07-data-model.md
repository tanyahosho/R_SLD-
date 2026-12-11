# 7. Data model: the SLD JSON

Every input (prompt, Excel, wizard, PDF, OCR, AI) becomes this JSON, and every output (drawing, BOM, Excel,
compare) reads it. It is defined once, in `backend/schema.py` (Pydantic), and mirrored in
`frontend/src/types.ts`.

## Structure

```mermaid
flowchart TD
    SLD["SLD<br/>one panel"] --> P["Project<br/>name, drawing no, date"]
    SLD --> PG["Page<br/>A4 to A0"]
    SLD --> SU["Supply<br/>source + voltage"]
    SLD --> BB["Busbars<br/>1 or 2"]
    SLD --> SE["Sections"]
    SE --> I["Incomer<br/>main breaker"]
    SE --> BC["Bus coupler<br/>joins 2 busbars"]
    SE --> M["Metering"]
    SE --> FD["Feeders<br/>breakers going out"]
    SE --> MO["Motor feeders"]
    SE --> O["Other<br/>enclosure, header"]
```

**In short:** A panel has some general details and a list of sections. Each section is one part of the panel.

| Field | Allowed values (from `options.yaml`) |
|---|---|
| `project.drawing_no` | `OL-YYYYMMDD-NNN`, made automatically |
| `page.size` / `orientation` | `A4` `A3` `A2` `A1` `A0` / `landscape` `portrait` |
| `supply.source` / `voltage` | `TRANSFORMER` `LT_SUPPLY` `GENERATOR` / `415V_3PH` `230V_1PH` |
| `busbar.material` / `neutral` | `CU` `AL` / `FULL` `HALF` |
| incomer `breaker` | `ACB` `MCCB` `ISOLATOR` |
| incomer `protection` / `elr` | IDMTL O/C + DTL E/F relays with protection CT / ZCT + ELR + shunt trip (earth leakage) |
| incomer `dm_link` | `EMS` `BMS` (what the digital meter reports to) |
| incomer `pole_text` | `""` (as components.yaml says) `4P` `TPN` (how 4 poles are written on the label) |
| bus coupler `breaker` | `ACB` `MCCB` |
| feeder `type` | `MCCB` `MCB` `RCCB` `RCBO` `FUSE_SWITCH` `ISOLATOR` |
| feeder `load_type` | `LOAD` `DB` `SB` `MCC` `TAG` |
| feeder / motor `extras` | `ELR` `METERING` `PROTECTION` `LAMPS` |
| motor `starter` | `AUTO` `DOL` `STAR_DELTA` |
| `poles` | 1 (SPN), 2 (DP), 3 (TP), 4 (TPN or 4P) |

## Section types

| `type` | Panel part (UI group) | Uses |
|---|---|---|
| `INCOMER` | Incoming | `params: IncomerParams` |
| `BUS_COUPLER` | Incoming | `params: BusCouplerParams` |
| `METERING` | | `params: MeteringParams` |
| `OUTGOING` | Outgoing | `feeders[]` |
| `MOTOR_FEEDER` | Outgoing | `motors[]` (the MCCB or MPCB is worked out from kW and starter) |
| `OTHER` | Other | `params: OtherParams` (enclosure, busduct header) |

## Example (`backend/tests/sample_sld.json`)

```json
{
  "project": {"name": "Demo Panel", "drawing_no": "OL-20261204-001", "date": "2026-12-04"},
  "page": {"size": "A4", "orientation": "landscape"},
  "supply": {"source": "TRANSFORMER", "voltage": "415V_3PH"},
  "busbar_sections": [{"id": "BS1", "rating_a": 800, "material": "CU", "neutral": "HALF"}],
  "sections": [
    {"id": "S1", "type": "INCOMER", "name": "Main Incomer", "busbar_section": "BS1",
     "params": {"breaker": "ACB", "rating_a": 800, "poles": 4, "ct_ratio": "800/5A",
                "mfm": true, "lamps": true, "spd": true}},
    {"id": "S2", "type": "OUTGOING", "name": "Lighting Feeders", "busbar_section": "BS1",
     "feeders": [{"id": "F1", "type": "MCCB", "rating_a": 100, "poles": 4, "load_name": "Lighting"},
                 {"id": "F3", "type": "MCB", "rating_a": 32, "poles": 2, "load_name": "AC"}]},
    {"id": "S3", "type": "MOTOR_FEEDER", "name": "Pump Starters", "busbar_section": "BS1",
     "motors": [{"id": "M1", "kw": 15, "starter": "STAR_DELTA", "load_name": "Pump"}]}
  ]
}
```

## Validation rules (enforced by `schema.py`)

- **Unknown fields are refused** (`extra="forbid"`). A typo in a field name is an error, not silently ignored.
- **Enum values** (page size, breaker type, starter ...) must be in `config/options.yaml`. Some enums are *open*
  (`open_enums`): a typed value like `switch disconnector` is stored as `SWITCH_DISCONNECTOR`.
- 1 or 2 busbar sections; section, feeder and motor IDs must be unique; every section must point to an existing
  busbar section.
- `rating_a` > 0, `kw` > 0, CT ratio like `800/5A` or `800/1A`.
- `trip_a` is optional; it defaults to `rating_a`. `trip_a` above `rating_a` is an engineering error (`validator.py`).

Engineering checks (no incomer, 2 busbars without a bus coupler, a feeder larger than the incomer, an ACB below its
smallest size, a 3-phase device on a 1-phase supply, Star-Delta on a small motor ...) are in
`validator.py`, not the schema. They give readable errors and warnings, plus a suggested fix from `autofix.py`.

## The generate result (what the frontend receives)

```jsonc
{
  "ok": true,                 // false: errors block the drawing
  "errors": [], "warnings": [],
  "sld": { /* the SLD JSON as used */ },
  "image_url": "/files/OL-...jpg",
  "pdf_url": "/files/OL-...pdf",
  "excel_url": "/files/OL-..._BOM.xlsx",
  "bom": [ /* BOM lines: section_id, section_name, category, item, spec, qty, unit, tags */ ],
  "counts": { /* totals per item for the UI */ },
  "other": { /* enclosure / busbar / header details */ },
  "suggestion": null          // when ok=false: a fixed SLD + the list of fixes
}
```

## Changing the SLD JSON safely

The SLD JSON is the contract between every module, so a change affects all of them. Follow this order:

1. `schema.py`: add the field **with a default**, so old saved chats and JSON files still load.
2. `frontend/src/types.ts`: mirror it.
3. Readers that can fill it: `text_sld.py`, `pdf_reader.py`, `sld_builder.py` / `steps.py`, `text_edit.py`.
4. Outputs that use it: `renderer.py`, `bom_engine.py`, `validator.py`, `compare.py`.
5. UI: `SectionEditor.tsx`, `describe.ts`, `PanelPreview.tsx` if it is shown.
6. Update `tests/sample_sld.json` if useful, run the checks, and update this file.
