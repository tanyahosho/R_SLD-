# 1. Overview

## What is R_SLD?

**Reverse SLD** (also called *R_iSLD*) is a web app for electrical engineers who design **electrical panels**. It makes **single line diagrams (SLDs)** and **bills of materials (BOMs)** for a panel in minutes
instead of hours.



## The problem it solves

| Without the app | With the app |
|---|---|
| Draw every SLD by hand in AutoCAD | Type the panel in one prompt and get the drawing |
| Count every breaker, CT, meter and lug by hand for the BOM | The BOM is built from rules automatically |
| Compare two consultant drawings line by line | Upload both and get a side-by-side BOM table |
| Small label changes on a PDF need CAD | Type "change 630A to 800A" and download the edited PDF |

## Who uses it

- **Design and estimation engineers:** make SLDs and preliminary BOMs for quotes.
- **Reviewers:** compare drawings from different consultants or revisions.
- **Developers (you):** maintain the rules, the component list and the drawing style.

## The four features

The top bar of the app has one button per feature.

```mermaid
flowchart TB
    APP(("The app"))
    APP --> G["Generate SLD<br/>text or Excel → drawing + BOM"]
    APP --> C["Compare SLDs<br/>2 or more drawings → difference table"]
    APP --> P["Edit PDF<br/>type a change → edited PDF"]
    APP --> H["History<br/>reopen earlier work"]
```

**In short:** Four buttons in the top bar, one per feature.

### 1. Generate SLD
- **From a prompt:** for example `MSB-1 panel. 1600A 4P ACB incomer ... 6 nos 250A TPN MCCB for lifts ...`
- **From an Excel BOM:** a `.xlsx` / `.csv` with Qty and Description columns. Each sheet or named block is one panel.
- **Outputs:** the SLD as a vector **PDF** and a **JPG** (page size A4 to A0, picked automatically), the BOM in
  **Excel** (by section and consolidated), and a front view of the panel.
- **Changes afterwards:** by prompt (`change F2 to 200A`, `remove F3-F6`, `add 2 nos 63A MCCB`), or with the
  **Edit components** form.
- **Checks:** engineering errors (for example a trip rating above the frame size) block generation, and a
  one-click **suggested fix** is offered. Warnings don't block.

### 2. Compare SLDs
Upload two or more drawings (CAD PDF, scanned PDF, image or JSON). The app reads each one into an SLD, builds
its BOM, and lines them up in a comparison table. A chat (AI, optional) answers questions about the differences.
Any uploaded drawing can also be opened for editing (**Edit SLD**).

### 3. Edit PDF
Edit an existing SLD PDF with plain-English prompts: replace or remove a meter, change a rating, add a symbol or
text, erase an area. Every change is first shown as a **revision cloud** (red = remove, blue = change,
green = add). Each apply makes a new version, with undo, redo and download.

### 4. History
Every chat (messages, drawing, BOM) is saved on the server and can be reopened from **History**.

## Core principles

These rules guide every decision in the project. Keep to them when you add features.

1. **Rules first, AI only as a fallback.** Reading prompts, Excel and PDFs is done by deterministic rules. The same
   input always gives the same output. AI is used only when the rules cannot read something, and only if it is
   configured.
2. **Free and open source only.** No paid tools or libraries. Paid AI is optional and never required.
3. **One source of truth.** The SLD JSON is the only data format between steps. Component names live in one file
   (`components.yaml`).
4. **Numbers live in YAML, not code.** Busbar sizes, factors, limits and page sizes are in `backend/config/*.yaml`.
5. **Never guess.** An unknown label is reported as "Not recognized" and logged, never drawn as something it might be.
6. **Match the reference consultant style.** Symbols and labels follow the consultant legend
   (`config/symbol_legend.yaml`, `reference_sld/*.png`).
7. **All UI text in English.**

## Key terms

| Term | Meaning |
|---|---|
| **SLD** | Single line diagram: a simplified drawing of an electrical panel, with one line per circuit |
| **Panel** | Electrical switchboard (415 V 3-phase / 230 V 1-phase) |
| **BOM** | Bill of materials: every item needed to build the panel, with quantities |
| **Incomer** | The main breaker that brings power into the panel (from a transformer, DG or LT supply) |
| **Feeder / Outgoing** | A breaker that sends power out of the panel to a load |
| **Bus coupler** | A breaker joining two busbar sections |
| **Busbar** | Copper or aluminium bars that carry power inside the panel |
| **ACB / MCCB / MCB** | Air circuit breaker / moulded case circuit breaker / miniature circuit breaker |
| **RCCB / ELCB / RCBO** | Earth-leakage (residual current) breakers |
| **AF / AT** | Frame rating / trip rating, e.g. `250AF/200AT` |
| **TPN / TP / DP / SPN / 4P** | Pole configurations |
| **CT / ZCT** | Current transformer / zero-sequence (core balance) CT |
| **DM / MFM / EMS** | Digital meter / multi-function meter / energy management system |
| **ELR / IDMTL / EF** | Earth leakage relay / inverse-time overcurrent relay / earth fault |
| **DOL / Star-delta** | Motor starter types |
| **MPCB / OLR** | Motor protection circuit breaker / overload relay |
| **SPD** | Surge protection device (surge arrester) |
| **Section** | One part of the panel: Incomer, Metering, Feeders, Motor feeders, Bus coupler, Other |
| **"Other" section** | Enclosure, mainbar, busduct header, testing (provisional logic, see FAQ) |
| **iSLD** | The existing internal tool this app is modelled on (section names, "Other" tables) |
| **Registry** | `components.yaml` + `registry.py`: the single list of components and their names |
| **Revision cloud** | Scalloped outline drawn around a change on a drawing |
