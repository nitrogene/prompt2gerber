# Technical Review: Cross-cutting correctness and release readiness

- **Reviewer / Agent Name:** GitHub Copilot
- **Date:** 2026-12-16
- **Audited Scope:** Repository architecture, CLI, schemas, LLM repair loop, MCP server, CI/release, and test evidence
- **Examined Reference / Version:** e023761dac577fc18e51850f9b03ae2f9dbbd985 (v0.1.13)
- **Overall Verdict:** 🟠 Approved with Reservations

---

## Executive Summary
The repository has a cohesive architecture, strong separation of reusable engines from KiCad adapters, and a broad 135-test unit suite that passes under the project's declared Python 3.13 toolchain. Ruff and mypy also pass with no findings. The principal risks are release documentation/toolchain inconsistency, weakened electrical net validation, partial-workspace persistence in the LLM repair loop, and a CI/e2e gate that does not run real KiCad/FastRoute builds on normal pushes or pull requests. These issues should be resolved before treating the alpha as a reliable fabrication workflow.

---

## Observations Summary

| Ref | Severity | Target / Scope | Summary Description |
| :--- | :--- | :--- | :--- |
| **B1** | 🔴 Blocking | `README.md`, `pyproject.toml`, installation compatibility | The README advertises Python 3.11+, but the package hard-requires Python 3.13+. |
| **I1** | 🟠 Important | `src/prompt2gerber/schemas/netlist.py` | A net is accepted with a single connection, and component pin names/numbers are not validated against the component catalog. |
| **I2** | 🟠 Important | `src/prompt2gerber/llm/repair.py` | Failed ERC repair attempts can leave the failed `netlist.json` and mutated `constraints.json` persisted in the workspace. |
| **I3** | 🟠 Important | `.github/workflows/ci.yml`, `.github/workflows/release.yml` | Real KiCad/FastRoute end-to-end validation is excluded from pull requests and release checks; unit coverage alone can release external-toolchain regressions. |
| **I4** | 🟠 Important | `src/prompt2gerber/mcp_server.py`, `src/prompt2gerber/cli/common.py` | MCP numeric build/search arguments are converted without range validation, so negative or excessive values can reach placement/routing tools. |
| **M1** | 🟢 Minor | Repository documentation | The README and changelog should consistently state the 3.13 minimum and the `uv.lock`/toolchain policy. |

---

## Detailed Observations & Recommendations

### 🔴 Blocking Observations (Critical)

#### B1. Python support declaration contradicts public installation guidance
- **Affected Targets / Scope:** `README.md:6`, `pyproject.toml:11`, `pyproject.toml:24`, `.github/workflows/ci.yml:23`
- **Technical Observation:** The README badge states Python 3.11+, but `pyproject.toml` requires `>=3.13` and declares/type-checks Python 3.13. CI also standardizes on 3.13 only.
- **Justification & Risk:** A user following the published badge or supporting 3.11-3.12 can obtain an install rejection instead of a working tool. During this audit, unconstrained `uv` selected 3.15 and dependency resolution failed while building `h5py` because HDF5 was unavailable; explicitly using 3.13 made the complete test suite pass. This leaves the local Python range, dependency ecosystem, and documentation inconsistent.
- **Recommended Solution:** Choose one supported range and enforce it everywhere. If 3.13 is intentional, change the README badge, installation text, and all documentation to 3.13+, and add an explicit Python 3.13 `.python-version`. If 3.11 support is intended, lower `requires-python`, mypy/Ruff target, CI matrix, and dependencies where compatible, then verify the full matrix.

---

### 🟠 Important Observations (Robustness & Reliability)

#### I1. Netlist validation permits incomplete electrical nets
- **Affected Targets / Scope:** `src/prompt2gerber/schemas/netlist.py:66-70`, `src/prompt2gerber/schemas/netlist.py:112-126`
- **Technical Observation:** `NetSpec.connections` has `min_length=1`, while the class and project documentation describe nets that connect two or more pins. `_validate_references()` validates designator existence but never validates `NetConnection.pin` against the component symbol/pin catalog.
- **Justification:** A valid Pydantic model can contain a one-pin net or a misspelled pin name. Pipeline 1 or PCB compilation may silently omit or reject it later, so ERC/DRC is less trustworthy as an electrical invariant. The strict-pad assignment in `pcb_adapter.py` may raise during board generation, but only after placement/export work has started.
- **Recommended Solution:** Set `connections` to `min_length=2`, and validate each `pin` as an existing symbol pin number/name. Preserve a normalized pin reference in the schema and emit a specific unknown-pin error naming the net and designator.

#### I2. Failed LLM/ERC repair attempts persist partial workspace state
- **Affected Targets / Scope:** `src/prompt2gerber/llm/repair.py:110-115`, `src/prompt2gerber/llm/repair.py:118-145`
- **Technical Observation:** The repair loop writes `netlist.json` and synchronizes board hints into `constraints.json` before KiCad ERC succeeds. If ERC fails or schematic compilation raises, it continues repairing, and if retries are exhausted it returns failure without rolling back the last payload.
- **Justification:** A failed `generate` can leave a workspace containing an invalid netlist and constraints that may appear valid to subsequent `build` commands. It also makes retry side effects difficult to distinguish from a successful generated design.
- **Recommended Solution:** Compile candidates against a temporary/staging directory or transactionally stage and replace both JSON contracts only after ERC success. On final failure, restore the pre-generation files or leave no generated design contracts and report that explicitly.

#### I3. Real external-toolchain validation is not a pull-request or release gate
- **Affected Targets / Scope:** `.github/workflows/ci.yml:62-85`, `.github/workflows/release.yml:46-53`
- **Technical Observation:** The scheduled/manual `e2e-kicad` job installs KiCad and runs smoke/minimal builds, but only `if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'`. Pull-request/push CI and tagged releases run unit tests, Ruff, mypy, and package builds without an unmocked KiCad/FastRoute build.
- **Justification:** KiCad CLI incompatibilities, FastRoute binary regressions, DRC/ERC behavior, and Gerber/STEP export failures can pass unit tests because many tests mock these boundaries. The release workflow can publish such a wheel.
- **Recommended Solution:** Add a bounded Linux E2E smoke job to pull requests and release validation, or require a reusable workflow gate before tag publication. Cache KiCad/FastRoute as appropriate and keep the smoke board small and time-bounded.

#### I4. MCP and CLI build parameters need server-side range checks
- **Affected Targets / Scope:** `src/prompt2gerber/mcp_server.py:33`, `src/prompt2gerber/mcp_server.py:113-115`, `src/prompt2gerber/mcp_server.py:185-187`, `src/prompt2gerber/cli/common.py:29-37`
- **Technical Observation:** MCP handlers convert `limit`, `iterations`, `passes`, `layout_retries`, and `max_time_sec` without validating positive ranges or upper bounds. The JSON schemas advertise limits for some fields, but the server does not enforce them before calling implementation code.
- **Justification:** Negative limits can produce surprising slicing, negative routing passes can reach external process arguments, and very large values can consume unbounded CPU/time. These inputs are controlled by JSON-RPC callers rather than the Typer CLI parser alone.
- **Recommended Solution:** Centralize integer validation (for example, iterations 1..100000, passes 1..100, layout_retries 1..10, max-time 0 or 1..3600) and reject invalid MCP arguments with a JSON-RPC tool error.

---

### 🟢 Minor Observations (Optimization & Polish)

#### M1. Make support and reproducibility documentation explicit
- **Affected Targets / Scope:** `README.md`, `CHANGELOG.md`, `pyproject.toml`, `.github/workflows/release.yml`
- **Observation & Proposal:** Align `README.md`, `CHANGELOG.md`, package classifiers, and CI around one Python minimum, and document whether Python 3.14/3.15 is intentionally supported. Add a release check that `uv.lock` is current and, for Python 3.13+, confirm that dependency wheels are available for supported platforms.
- **Components / Nets Concerned:** None; repository packaging and documentation.
- **Expected Benefit:** Fewer failed installations, clearer release reproducibility, and less ambiguity for Windows/macOS/Linux users.
