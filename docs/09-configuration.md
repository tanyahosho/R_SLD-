# 9. Configuration

Two kinds of configuration:

1. **Rule files** in `backend/config/*.yaml`. They are in git and hold every engineering number and every
   component name. **Change numbers here, not in code.**
2. **`.env`** in `backend/`. It isn't in git, is optional, and only holds AI fallback settings.

```mermaid
flowchart LR
    C["components.yaml<br/>component names"] --> A(("App"))
    O["options.yaml<br/>allowed values, limits"] --> A
    S["section_templates.yaml<br/>form questions"] --> A
    B["bom_rules.yaml<br/>BOM and check numbers"] --> A
    E[".env<br/>AI settings, optional"] --> A
```

**In short:** Four rule files and one optional settings file control the app.

## components.yaml: every component

The single list of components: their id, the words and labels consultants use, the symbol shape, the drawing label
style, and extra BOM lines. It is read by `registry.py` and used by every reader and output.

```yaml
# a real block from components.yaml
ISOLATOR:
  name: Isolator / switch disconnector
  category: switch
  words: [ISOLATOR, ISOL]                                 # names people write
  patterns: ['\bSWITCH\s*DISC', 'LOAD\s*BREAK\s*SWITCH']  # regex for harder labels
  skip_in_drawings: [ISOL]   # on a drawing, "63A TPN ISOL" is the local isolator at the load
  shape: isolator            # symbol drawn by renderer.py
  label: ISOL                # written on the drawing
  pole_style: 4p             # 4 poles written "4P" (not "TPN")
  symbol: {key: isolator, shape: isolator, label: ISOL, rating: *breaker_rating}   # Edit PDF symbol
```

Full guide: [COMPONENT_REGISTRY.md](COMPONENT_REGISTRY.md). The top of the YAML file also documents every field.

**After editing:** `registry.py validate`, then `tests.test_registry`, then restart or `POST /api/registry/reload`.

## options.yaml: allowed values and limits

| Key | What |
|---|---|
| `page_sizes`, `orientations`, `page_dimensions_in` | A4 to A0, landscape or portrait, sizes in inches |
| `supply_sources`, `voltages` | Transformer / LT supply / DG; 415V 3Ph / 230V 1Ph |
| `busbar_ratings`, `materials`, `neutral_sizes` | Busbar choices |
| `section_types`, `panel_sections` | Section types and how they group into Incoming / Outgoing / Other |
| `incomer_breakers`, `incomer_ratings`, `bus_coupler_breakers` | Incomer and coupler choices |
| `feeder_types`, `feeder_ratings`, `poles`, `feeder_extras`, `feeder_ends` | Feeder choices |
| `starters`, `motor_kw` | Motor choices |
| `enclosure_wp`, `enclosure_types`, `header_csa` | "Other" section choices |
| `drawing` | JPG dpi, max pixels, drawing number prefix (`OL`) |
| `limits` | `max_input_chars` (7000), `max_sections` (30), `max_devices_per_section` (120) |
| `open_enums` | Enums where a typed value outside the list is accepted |

## section_templates.yaml: wizard and layout

Wizard questions and defaults per section type, and the width of each section on the drawing.

## bom_rules.yaml: engineering rules for the BOM and checks

| Key | What |
|---|---|
| `busbar` | Current density per mm², standard sizes, phase runs, neutral fraction, support spacing |
| `enclosure` | Material (CRCA), IP rating, height, depth |
| `incomer`, `metering`, `bus_coupler` | CT spec, ACB accessories, meters, lamps, SPD and their BOM items |
| `lugs` | Cable lugs above a minimum rating |
| `outgoing` | MCCB handle, DIN rail, fuse links |
| `motor` | MPCB / OLR ranges, star-delta factor (`star_delta_mccb_factor`, 1.25), contactors |
| `extras` | BOM items for ELR, metering, protection and lamps on feeders |
| `validation` | Limits used by `validator.py` |
| `ct_secondary` | Default CT secondary (5A) |
| `other` | **Provisional** "Other" section logic: cosmos dimensions, enclosure, header, testing |

> The `other` block is a simple placeholder. It is to be replaced by the iSLD lookup tables
> (`AI_COSMOS_DIMENSION`, `AI_ENCLOSURE_COMPONENT_DIMENSION`, `AI_BUSBAR_LAYER_STEP`). See [FAQ](11-faq.md).

## symbol_legend.yaml: reference legend (documentation only)

The consultant legend: each symbol's name, how the reference drawing draws it, and whether the app supports it
yet (`in_app: yes/no`). **The code does not read this file.** Use it with `reference_sld/*.png` as the style
reference when adding symbols.

## .env

Copy `backend/.env.example` to `backend/.env`. Everything works with it empty.

| Key | Default | Purpose |
|---|---|---|
| `OLLAMA_MODEL` | empty | e.g. `qwen2.5:7b`. Free local AI, tried **first** |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server |
| `AI_API_KEY` | empty | Any OpenAI-compatible API, used if `OLLAMA_MODEL` is empty |
| `AI_BASE_URL` | Alibaba Model Studio URL | Base URL for that API |
| `AI_MODEL` | see `.env.example` | Model name for that API |
| `GEMINI_API_KEY` | empty | Gemini, used last (has a usage limit) |
| `GEMINI_MODEL` | see `.env.example` | Gemini model |
| `READ_DRAWINGS_WITH_AI` | `0` | `1` lets Gemini read drawings that OCR cannot read in Compare |

**Never commit `.env`.** It is already in `.gitignore`.
