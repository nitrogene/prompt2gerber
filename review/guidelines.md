# Reviewer Guidelines — prompt2gerber

Welcome! This document outlines instructions, technical requirements, and reporting standards for any **reviewer** (AI agent or human engineer) auditing the **prompt2gerber** project.

The goal of a technical review is to provide rigorous, evidence-based critical scrutiny to ensure reliability, safety, maintainability, and adherence to project requirements.

---

## 1. Format & Naming Conventions

### File Naming
Submit your review inside the `review/` directory using the following format:
`review/reviewXXX.md` *(e.g., `review001.md`, `review_architecture_01.md`)*.

> [!NOTE]
> **Lifecycle:** Once your review is placed in `review/`, the project team (user and AI assistant) will evaluate your observations, arbitrate each item, integrate accepted action points into `TODO.md`, and then **delete** your `reviewXXX.md` file. Deletion signifies full resolution and keeps the intake clean for subsequent reviews.

### Mandatory Metadata Header
Every review **must begin** with this metadata block to guarantee full audit traceability:

```markdown
# Technical Review: [Short and descriptive title]

- **Reviewer / Agent Name:** [E.g. Claude, Gemini, Domain Expert, etc.]
- **Date:** [YYYY-MM-DD]
- **Audited Scope:** [E.g. Module / Subsystem / Architecture / PR / Release]
- **Examined Reference / Version:** [Git commit hash, tag, or document version]
- **Overall Verdict:** [🟢 Approved / 🟠 Approved with Reservations / 🔴 Rejected (Critical fixes required)]
```

---

## 2. Project Context, Audit Axes & Pitfalls to Avoid (Domain-Specific)

> [!IMPORTANT]
> **Customize this section for your project's domain** (e.g., Embedded Firmware, Hardware/PCB, Web/Backend, Mechanical CAD).

### 2.0 Universal Auditor Mindset: Tabula Rasa & Evidence-Based Scrutiny
- Disregard any prior conversational memory or unverified assumptions. Adopt the stance of an impartial third-party auditor discovering the project fresh.
- Ground every observation strictly in versioned repository artifacts (source files, specs, schematics, tests, datasheets, logs).
- Cross-check documentation claims against actual implementation and authoritative references before raising an alert.

### 2.1 Project Context & Known Constraints
- **Target Environment & Scope:** `prompt2gerber` is a `uv tool`-installable Python 3.11+ CLI package (Windows, macOS, and Linux; KiCad 9/10 `kicad-cli` + `pcbnew` + cached portable native Rust FastRoute CLI). It scaffolds standalone PCB workspaces (`--init <Project> --agent <Agent>`) and compiles `netlist.json` + `constraints.json` into ERC-checked `.kicad_sch` (Pipeline 1) and placed/routed/DRC-checked `.kicad_pcb` + Gerber/Excellon/SVG/PCBA/STEP outputs (Pipeline 2), alongside `kb.py`, `pcb_ui.py`, and `mcp_server.py`.
- **Core Stack & Architecture:**
  - `src/prompt2gerber/schemas/`: Strict Pydantic v2 contracts (`Netlist`, `BoardConstraints`, `PcbManifest`, `ComponentDefinition`).
  - `src/prompt2gerber/engines/`: Pure EDA-agnostic algorithms (simulated annealing placer, EMC physics, DSN patcher/metrics, FastRoute runner, GND stitcher, group rules, analog buck sizing). Must remain free of KiCad/project-specific hardcoding.
  - `src/prompt2gerber/kicad/`: Isolated KiCad CLI / `pcbnew` / SKiDL adapters (`sch_compiler.py`, `sch_layout.py`, `pcb_adapter.py`, `indexer.py`, `discovery.py`, `sexp.py`).
  - `src/prompt2gerber/templates/`: Packaged workspace & agent adapter templates (`importlib.resources`).
- **Current Progress State:** See `TODO.md` and `CHANGELOG.md` (Steps 1–6 complete; optional backlog items open). All code, docs, and identifiers must be in English (`AGENTS.md`).

### 2.2 Domain-Specific Audit Axes
- **Axis 1 — Electrical & EDA Safety / Invariants:** Pydantic validation, group rules, KiCad ERC/DRC accuracy, keepout/mounting-hole/polygon boundary enforcement, and no silent fallbacks that hide broken netlists or overlapping placements.
- **Axis 2 — Determinism & Solver Quality:** Reproducibility (seeded simulated annealing, adaptive `multi_start` and wall-clock caps for FastRoute), closed-loop placement/routing guardrails (`overlaps > 0` abort before FastRoute), and DSN unit/class patching fidelity.
- **Axis 3 — Toolchain & Cross-Version Compatibility:** KiCad 9/10 discovery, FastRoute CLI headless flags (`--optimizer-mode=parallel`, `--max-time`, `--diagnose`), O(N) S-expression parsing without regex backtracking, and Windows path/encoding handling (`UTF-8`).
- **Axis 4 — Packaging, Templates & Agent UX:** `uv tool` editable/wheel packaging (`data/components/`, `data/knowledge/`, `templates/`), accurate `AGENTS.md` / `datasheet-extract` instructions, live progress reporting, and `build_history.jsonl` observability.
- **Axis 5 — Code Quality, Testing & Documentation:** No duplicated logic, shallow helpers, `ruff check src tests` and `mypy src/prompt2gerber` clean, comprehensive `pytest` unit/integration coverage (without polluting repo root), and `TODO.md`/`CHANGELOG.md` synchronization.

### 2.3 Known Design Decisions (Do Not Flag)
- **Adaptive FastRoute `multi_start` and attempt budget (`pipeline2.py`):** Simple boards start fast (`multi_start=1`, 180 s) and complex boards start at `(2, 240 s)`, escalating to `multi_start=4` and full adaptive time on retries.
- **Hierarchical block-per-sheet schematics (`write_hierarchical_schematic`):** Intentional replacement for `skidl.generate_schematic()`, which hangs on dense nets like `GND`.
- **Copper plane zones added post-SES (`import_ses`):** Intentional to prevent autorouter issues on pre-existing inner-layer zones (`layers >= 4`).
- **No post-annealing legalization move:** Placement optimization stays strictly inside simulated annealing so EMC/cost invariants are not silently broken afterward.

---

## 3. Mandatory Criticality Classification

Observations must be strictly categorized into 3 severity levels:

### 🔴 1. Blocking / Critical (*High / Critical*)
*Issues that prevent operation, break core invariants, or introduce severe safety/security/data-loss risks.*

### 🟠 2. Important (*Medium*)
*Issues that compromise robustness, reliability, edge-case handling, performance, or compliance.*

### 🟢 3. Minor / Suggestion (*Low / Info*)
*Opportunities to improve clarity, cost, ergonomics, testability, or maintainability.*

---

## 4. Expectations for High-Quality Feedback

For observations to be directly actionable, each remark must provide:

1. **Pinpoint Precision:** Cite exact file paths, line ranges, symbols, modules, or component/net identifiers.
2. **Technical Demonstration (Why?):** Support analysis with concrete evidence, calculations, traces, specs, or standards.
3. **Turnkey Actionable Solution (How to fix?):** Propose a clear, concrete remediation step without speculative placeholders.

---

## 5. Review Template (`reviewXXX.md`)

Copy and complete the template below in your `review/reviewXXX.md` file:

```markdown
# Technical Review: [Short title of your audit]

- **Reviewer / Agent Name:** [Your name / AI model]
- **Date:** [YYYY-MM-DD]
- **Audited Scope:** [Module / Subsystem / Architecture]
- **Examined Reference / Version:** [Git commit hash or document version]
- **Overall Verdict:** [🟢 Approved / 🟠 Approved with Reservations / 🔴 Rejected]

---

## Executive Summary
[3 to 5 sentence summary on overall health, compliance, and key priorities.]

---

## Observations Summary

| Ref | Severity | Target / Scope | Summary Description |
| :--- | :--- | :--- | :--- |
| **B1** | 🔴 Blocking | `...` | ... |
| **I1** | 🟠 Important | `...` | ... |
| **M1** | 🟢 Minor | `...` | ... |

---

## Detailed Observations & Recommendations

### 🔴 Blocking Observations (Critical)

#### B1. [Descriptive Title]
- **Affected Targets / Scope:** `...`
- **Technical Observation:** [Detailed problem description]
- **Justification & Risk:** [Evidence, calculation, spec, or standard demonstrating hazard]
- **Recommended Solution:** [Concrete actionable fix]

---

### 🟠 Important Observations (Robustness & Reliability)

#### I1. [Recommendation Title]
- **Affected Targets / Scope:** `...`
- **Technical Observation:** [Description]
- **Justification:** [Impact on reliability, edge cases, or compliance]
- **Recommended Solution:** [Recommended change]

---

### 🟢 Minor Observations (Optimization & Polish)

#### M1. [Optimization Title]
- **Affected Targets / Scope:** `...`
- **Observation & Proposal:** [Concrete improvement suggestion]
- **Expected Benefit:** [Maintainability, clarity, cost, or testability gain]
```
