"""Automated LLM repair loop: prompt -> netlist.json -> Pydantic -> group rules -> ERC."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from prompt2gerber.engines.group_rules import validate_component_groups
from prompt2gerber.kicad.sch_compiler import ErcReport, compile_netlist_to_schematic
from prompt2gerber.llm.client import (
    LLMCallable,
    OpenAICompatibleClient,
    build_netlist_context,
)
from prompt2gerber.schemas import BoardConstraints, ComponentDefinition, Netlist, load_component_db

logger = logging.getLogger("prompt2gerber.llm.repair")


@dataclass(frozen=True)
class RepairResult:
    """Result of `generate_and_repair_netlist`."""

    success: bool
    iterations: int
    netlist: Netlist | None
    erc: ErcReport | None
    errors_history: list[str] = field(default_factory=list)
    failure_summary: str = ""


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically via a temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _detect_prompt_mpns(prompt: str, db: dict[str, ComponentDefinition]) -> set[str]:
    """Detect catalog MPNs referenced directly or by prefix (>= 5 chars) in `prompt`."""
    prompt_up = prompt.upper()
    tokens = {
        tok for tok in re.findall(r"[A-Z0-9][A-Z0-9_-]{4,}", prompt_up) if len(tok) >= 5
    }
    matched: set[str] = set()
    for comp in db.values():
        mpn_up = comp.mpn.upper()
        if mpn_up in prompt_up or any(mpn_up.startswith(tok) for tok in tokens):
            matched.add(comp.mpn)
    return matched


def _extract_payload_mpns(raw_payload: Any, db: dict[str, ComponentDefinition]) -> set[str]:
    """Extract catalog MPNs referenced in a raw LLM `netlist.json` payload."""
    if not isinstance(raw_payload, dict):
        return set()
    raw_comps = raw_payload.get("components")
    if not isinstance(raw_comps, dict):
        return set()
    by_mpn_up = {c.mpn.upper(): c.mpn for c in db.values()}
    by_sym: dict[str, list[str]] = {}
    for c in db.values():
        if c.symbol:
            by_sym.setdefault(c.symbol, []).append(c.mpn)

    matched: set[str] = set()
    for entry in raw_comps.values():
        if not isinstance(entry, dict):
            continue
        for key in ("mpn", "value"):
            val = entry.get(key)
            if isinstance(val, str) and val.strip():
                up = val.strip().upper()
                if up in by_mpn_up:
                    matched.add(by_mpn_up[up])
                elif len(up) >= 5:
                    for mpn_up, canonical in by_mpn_up.items():
                        if mpn_up.startswith(up):
                            matched.add(canonical)
        sym = entry.get("symbol")
        if isinstance(sym, str) and sym in by_sym and len(by_sym[sym]) == 1:
            matched.add(by_sym[sym][0])
    return matched


def _validate_db_pins(netlist: Netlist, db: dict[str, ComponentDefinition]) -> list[str]:
    """Validate netlist connection pins against known `component_db` pinouts before ERC."""
    by_mpn_up = {c.mpn.upper(): c for c in db.values()}
    by_sym: dict[str, list[ComponentDefinition]] = {}
    for c in db.values():
        if c.symbol:
            by_sym.setdefault(c.symbol, []).append(c)

    ref_to_def: dict[str, ComponentDefinition] = {}
    for ref, comp in netlist.components.items():
        cdef: ComponentDefinition | None = None
        if comp.mpn and comp.mpn.strip().upper() in by_mpn_up:
            cdef = by_mpn_up[comp.mpn.strip().upper()]
        elif comp.value and comp.value.strip().upper() in by_mpn_up:
            cdef = by_mpn_up[comp.value.strip().upper()]
        elif comp.symbol and comp.symbol in by_sym and len(by_sym[comp.symbol]) == 1:
            cdef = by_sym[comp.symbol][0]
        if cdef is not None and cdef.pins:
            ref_to_def[ref] = cdef

    errors: list[str] = []
    for net in netlist.nets:
        for conn in net.connections:
            cdef = ref_to_def.get(conn.ref)
            if cdef is None:
                continue
            valid_pins = {str(p.number) for p in cdef.pins}
            if str(conn.pin) not in valid_pins:
                sample = ", ".join(sorted(valid_pins)[:12])
                errors.append(
                    f"{net.name}: {conn.ref}.{conn.pin} is not a valid pin on {cdef.mpn} "
                    f"(valid pins: {sample})"
                )
    return errors


def _sync_board_hints_to_constraints(netlist: Netlist, workspace_dir: Path) -> None:
    """Propagate optional `netlist.board_hints` into `constraints.json` when present."""
    if not netlist.board_hints:
        return
    constraints_path = workspace_dir / "constraints.json"
    if not constraints_path.is_file():
        return

    constraints = BoardConstraints.model_validate(
        json.loads(constraints_path.read_text(encoding="utf-8"))
    )
    hints = netlist.board_hints
    if hints.width_mm is not None:
        constraints.board.width_mm = hints.width_mm
    if hints.height_mm is not None:
        constraints.board.height_mm = hints.height_mm
    constraints.board.layers = hints.layers
    if hints.mounting_holes:
        constraints.board.mounting_holes = [
            mh.model_dump(mode="json", exclude_none=True) for mh in hints.mounting_holes
        ]

    _atomic_write_text(
        constraints_path,
        json.dumps(constraints.model_dump(mode="json", by_alias=True, exclude_none=True), indent=2)
        + "\n",
    )
    logger.info(
        "Synced board_hints to %s (width=%s, height=%s, layers=%s, mounting_holes=%d)",
        constraints_path,
        constraints.board.width_mm,
        constraints.board.height_mm,
        constraints.board.layers,
        len(constraints.board.mounting_holes),
    )


def _format_erc_feedback(erc: ErcReport, attempt: int) -> str:
    """Format structured, actionable ERC error feedback for the LLM repair loop."""
    lines = [f"Attempt {attempt} KiCad ERC failed ({erc.errors_count} error(s)):"]
    for viol in erc.violations:
        if str(viol.get("severity", "")).lower() != "error":
            continue
        vtype = str(viol.get("type", "erc"))
        desc = str(viol.get("description", "")).strip()
        items = viol.get("items") or []
        item_descs = [
            str(it.get("description", "")).strip()
            for it in items[:2]
            if isinstance(it, dict) and it.get("description")
        ]
        suffix = f" [items: {'; '.join(item_descs)}]" if item_descs else ""
        lines.append(f"- [{vtype}] {desc}{suffix}")
    return "\n".join(lines)


def generate_and_repair_netlist(
    prompt: str,
    workspace_dir: Path,
    max_retries: int = 3,
    llm_client: LLMCallable | None = None,
) -> RepairResult:
    """Iteratively synthesize and repair `netlist.json` until Pydantic, group rules, and ERC pass."""
    ws = Path(workspace_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    client: LLMCallable = llm_client or OpenAICompatibleClient()
    db = load_component_db(workspace_dir=ws)
    selected_mpns: set[str] = _detect_prompt_mpns(prompt, db)
    last_context_mpns: tuple[str, ...] | None = None
    system_prompt = ""

    errors_history: list[str] = []
    last_feedback = ""

    for attempt in range(1, max_retries + 1):
        cur_mpns = tuple(sorted(selected_mpns))
        if cur_mpns != last_context_mpns:
            context = build_netlist_context(selected_mpns=cur_mpns or None)
            system_prompt = (
                "You are an expert PCB hardware engineer. Output ONLY valid JSON matching the `Netlist` "
                "schema (`netlist.json`). Never invent KiCad symbols or footprints outside the catalog.\n\n"
                + context
            )
            last_context_mpns = cur_mpns

        user_prompt = (
            f"Hardware request:\n{prompt}\n"
            if not last_feedback
            else (
                f"Hardware request:\n{prompt}\n\n"
                f"Previous attempt failed validation/ERC with these exact errors:\n{last_feedback}\n\n"
                "Return a corrected `netlist.json` fixing all errors above."
            )
        )

        try:
            raw_payload = client(system_prompt, user_prompt)
        except (OSError, TimeoutError, RuntimeError, ValueError, TypeError) as exc:
            err_msg = f"Attempt {attempt} LLM request failed: {exc}"
            logger.warning("%s", err_msg)
            errors_history.append(err_msg)
            last_feedback = err_msg
            continue

        selected_mpns |= _extract_payload_mpns(raw_payload, db)

        try:
            netlist = Netlist.model_validate(raw_payload)
        except (ValidationError, ValueError, TypeError) as exc:
            err_msg = f"Attempt {attempt} schema validation failed: {exc}"
            errors_history.append(err_msg)
            last_feedback = err_msg
            continue

        group_report = validate_component_groups(netlist)
        if not group_report.ok:
            joined = "; ".join(i.message for i in group_report.errors)
            err_msg = f"Attempt {attempt} group validation failed: {joined}"
            errors_history.append(err_msg)
            last_feedback = err_msg
            continue

        pin_errors = _validate_db_pins(netlist, db)
        if pin_errors:
            joined = "; ".join(pin_errors[:6])
            err_msg = f"Attempt {attempt} component pinout validation failed: {joined}"
            errors_history.append(err_msg)
            last_feedback = err_msg
            continue

        try:
            _, _, erc = compile_netlist_to_schematic(netlist, ws)
        except (ValueError, RuntimeError, OSError) as exc:
            err_msg = f"Attempt {attempt} schematic compilation failed: {exc}"
            errors_history.append(err_msg)
            last_feedback = err_msg
            continue

        if erc.ok:
            _atomic_write_text(
                ws / "netlist.json",
                json.dumps(
                    netlist.model_dump(mode="json", by_alias=True, exclude_none=True), indent=2
                )
                + "\n",
            )
            _sync_board_hints_to_constraints(netlist, ws)
            return RepairResult(
                success=True,
                iterations=attempt,
                netlist=netlist,
                erc=erc,
                errors_history=errors_history,
            )

        err_msg = _format_erc_feedback(erc, attempt)
        errors_history.append(err_msg)
        last_feedback = err_msg

    summary = (
        f"Failed to produce an ERC-clean netlist after {max_retries} attempt(s). "
        f"Last error: {errors_history[-1] if errors_history else 'unknown'}"
    )
    return RepairResult(
        success=False,
        iterations=max_retries,
        netlist=None,
        erc=None,
        errors_history=errors_history,
        failure_summary=summary,
    )
