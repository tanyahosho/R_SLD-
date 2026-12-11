# Reverse SLD: Documentation

Start here if you are new to the project. Read the files in order. Together they explain what the app does,
how it is built, why it is built that way, and where it is going.

> Diagrams are written in [Mermaid](https://mermaid.js.org/). GitHub and VS Code (with the "Markdown Preview
> Mermaid Support" extension) draw them automatically.

## Reading order

| # | File | Read it to learn | Time |
|---|---|---|---|
| 1 | [01-overview.md](01-overview.md) | What the app is, who uses it, its four features, key terms | 10 min |
| 2 | [02-getting-started.md](02-getting-started.md) | Install, run and test it on your computer | 15 min |
| 3 | [03-architecture.md](03-architecture.md) | How the pieces fit together (system diagram, layers, design rules) | 20 min |
| 4 | [04-workflows.md](04-workflows.md) | What happens step by step for every feature (sequence diagrams) | 25 min |
| 5 | [05-tech-stack.md](05-tech-stack.md) | Every library used, **why** it was chosen, and its license | 10 min |
| 6 | [06-code-structure.md](06-code-structure.md) | Every folder and file, and what it does | 15 min |
| 7 | [07-data-model.md](07-data-model.md) | The SLD JSON, the central data format of the app | 10 min |
| 8 | [08-api-reference.md](08-api-reference.md) | Every backend endpoint | 10 min |
| 9 | [09-configuration.md](09-configuration.md) | The YAML rule files and `.env` settings | 10 min |
| 10 | [COMPONENT_REGISTRY.md](COMPONENT_REGISTRY.md) | Deep dive: how components are recognised, how to add one | 30 min |
| 11 | [10-roadmap.md](10-roadmap.md) | What can be built next | 10 min |
| 12 | [11-faq.md](11-faq.md) | Common questions with answers, plus open questions still to decide | 10 min |

## The project in one picture

```mermaid
flowchart LR
    A["1. Engineer gives input<br/>text, Excel, PDF or image"] --> B["2. App reads it<br/>with fixed rules"]
    B --> C["3. Turns it into one<br/>standard panel format"]
    C --> D["4. Gives back the<br/>drawing + material list"]
```

**In short:** Whatever the engineer gives, the app turns it into one standard format, and makes the drawing and the BOM from that.

**In one sentence:** an engineer describes an electrical panel (or uploads a BOM or an existing drawing), and the app
reads it **with rules, not AI**, turns it into one standard **SLD JSON**, and from that JSON draws the single
line diagram and builds the bill of materials.

## Quick links

- Setup and run commands: [02-getting-started.md](02-getting-started.md)
- Feature usage guide (prompt formats, edit commands): [../README.md](../README.md)
- Add or rename a component: [COMPONENT_REGISTRY.md](COMPONENT_REGISTRY.md), section 8
- Open questions to decide: [11-faq.md](11-faq.md#open-questions)

## Keeping these docs up to date

When you change behaviour, update the doc that describes it in the same commit:

| You changed | Update |
|---|---|
| An endpoint | [08-api-reference.md](08-api-reference.md) |
| A file or folder (added, renamed, removed) | [06-code-structure.md](06-code-structure.md) |
| A library | [05-tech-stack.md](05-tech-stack.md) |
| The SLD JSON (`schema.py`) | [07-data-model.md](07-data-model.md) |
| A YAML file or `.env` key | [09-configuration.md](09-configuration.md) |
| A feature's flow | [04-workflows.md](04-workflows.md) |
| A decision on an open question | [11-faq.md](11-faq.md): move it from "Open" to "Answered" |
