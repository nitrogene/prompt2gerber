"""Deterministic hardware bring-up checklist generator (`docs/bringup.md` + `docs/bringup.json`).

KB reference: `dfm-006` (TestPoint probes on GND and power rails).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from prompt2gerber.schemas import BoardConstraints, Netlist

_PASSIVE_PREFIXES = ("R", "C", "L", "FB")


def _sanitize_id(raw: str) -> str:
    """Sanitize step ID components to `[A-Za-z0-9_-]`."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")
    return cleaned or "item"


def _is_test_point(ref: str, netlist: Netlist) -> bool:
    comp = netlist.components.get(ref)
    if comp is None:
        return False
    return (
        comp.role.lower() in {"test_point", "testpoint", "tp"}
        or "testpoint" in comp.symbol.lower()
        or "testpoint" in comp.footprint.lower()
        or ref.upper().startswith("TP")
    )


def _is_passive_ref(ref: str) -> bool:
    prefix = re.match(r"^([A-Za-z]+)", ref)
    return bool(prefix and prefix.group(1).upper() in _PASSIVE_PREFIXES)


def _probe_info(net_name: str, netlist: Netlist) -> dict[str, Any]:
    """Return structured probe target (`TP_*` if present, else non-passive pin, else first pin)."""
    for net in netlist.nets:
        if net.name != net_name or not net.connections:
            continue
        tps = [c for c in net.connections if _is_test_point(c.ref, netlist)]
        if tps:
            tp = tps[0]
            return {"ref": tp.ref, "pin": str(tp.pin), "label": tp.ref, "is_tp": True}
        preferred = [c for c in net.connections if not _is_passive_ref(c.ref)]
        chosen = preferred[0] if preferred else net.connections[0]
        return {
            "ref": chosen.ref,
            "pin": str(chosen.pin),
            "label": f"{chosen.ref}.{chosen.pin} (no TP)",
            "is_tp": False,
        }
    return {"ref": "", "pin": None, "label": net_name, "is_tp": False}


def _probe_label(net_name: str, netlist: Netlist) -> str:
    """Return preferred probe label (`TP_*` if present, else fallback `<ref>.<pin>`)."""
    info = _probe_info(net_name, netlist)
    if info["is_tp"]:
        return f"`{info['ref']}`"
    if info["ref"]:
        return f"`{info['ref']}.{info['pin']}` (no TP)"
    return f"`{net_name}`"


def build_bringup_plan(
    netlist: Netlist,
    constraints: BoardConstraints | None = None,
) -> dict[str, Any]:
    """Build structured JSON bring-up plan shared between `bringup.md`, `bringup.json`, and `bringup ui`."""
    gnd_probe = _probe_info("GND", netlist)
    rail_items = list(netlist.power_rails.items())
    ordered_rails = sorted(
        rail_items,
        key=lambda kv: (0 if kv[1].type.lower() == "input" else 1, -kv[1].nominal_v, kv[0]),
    )

    steps: list[dict[str, Any]] = [
        {
            "id": "vis-bridges",
            "phase": "visual",
            "power_off": True,
            "title": "Check fine-pitch ICs and edge connectors for solder bridges or tombstones",
            "expected": "No bridges, opens, or tombstones",
            "unit": "",
            "probe_pos": None,
            "probe_neg": None,
        },
        {
            "id": "vis-orient",
            "phase": "visual",
            "power_off": True,
            "title": "Verify orientation of all ICs (pin 1 dot), diodes/LEDs, and polarized caps",
            "expected": "All polarized parts oriented correctly",
            "unit": "",
            "probe_pos": None,
            "probe_neg": None,
        },
        {
            "id": "vis-edges",
            "phase": "visual",
            "power_off": True,
            "title": "Confirm mounting holes and board edges are free of solder or copper debris",
            "expected": "Clean edges and holes",
            "unit": "",
            "probe_pos": None,
            "probe_neg": None,
        },
    ]

    for rail_name, rail_spec in ordered_rails:
        steps.append(
            {
                "id": f"res-{_sanitize_id(rail_name)}",
                "phase": "continuity",
                "power_off": True,
                "title": f"{rail_name} ({rail_spec.nominal_v:g} V) vs GND",
                "expected": "> 100 Ω (no dead short; bulk caps may charge slowly)",
                "unit": "Ω",
                "probe_pos": _probe_info(rail_name, netlist),
                "probe_neg": gnd_probe,
            }
        )

    if len(ordered_rails) >= 2:
        for idx, (ra, _) in enumerate(ordered_rails):
            for rb, _ in ordered_rails[idx + 1 :]:
                steps.append(
                    {
                        "id": f"iso-{_sanitize_id(ra)}-{_sanitize_id(rb)}",
                        "phase": "isolation",
                        "power_off": True,
                        "title": f"Isolation {ra} ↔ {rb}",
                        "expected": "No short between rails",
                        "unit": "Ω",
                        "probe_pos": _probe_info(ra, netlist),
                        "probe_neg": _probe_info(rb, netlist),
                    }
                )

    diff_pairs = constraints.differential_pairs if constraints is not None else []
    for pair in diff_pairs:
        steps.append(
            {
                "id": f"diff-{_sanitize_id(pair.p)}-{_sanitize_id(pair.n)}",
                "phase": "diff_pair",
                "power_off": True,
                "title": f"Diff pair {pair.p} / {pair.n}",
                "expected": "No short to GND or between P/N (~120 Ω if CAN terminated)",
                "unit": "Ω",
                "probe_pos": _probe_info(pair.p, netlist),
                "probe_neg": _probe_info(pair.n, netlist),
            }
        )

    for rail_name, rail_spec in ordered_rails:
        vmin = rail_spec.nominal_v * 0.95
        vmax = rail_spec.nominal_v * 1.05
        steps.append(
            {
                "id": f"pwr-{_sanitize_id(rail_name)}",
                "phase": "power_on",
                "power_off": False,
                "title": f"{rail_name} ({rail_spec.type})",
                "expected": f"{vmin:.2f} V – {vmax:.2f} V (nom. {rail_spec.nominal_v:g} V)",
                "unit": "V",
                "min_v": round(vmin, 3),
                "max_v": round(vmax, 3),
                "probe_pos": _probe_info(rail_name, netlist),
                "probe_neg": gnd_probe,
            }
        )

    for ref, comp in sorted(netlist.components.items()):
        if "led" in comp.symbol.lower() or "led" in comp.role.lower():
            steps.append(
                {
                    "id": f"fn-led-{_sanitize_id(ref)}",
                    "phase": "functional",
                    "power_off": False,
                    "title": f"Verify LED {ref} ({comp.value or comp.role})",
                    "expected": "Expected illumination/blink behavior",
                    "unit": "",
                    "probe_pos": {"ref": ref, "pin": None, "label": ref, "is_tp": False},
                    "probe_neg": None,
                }
            )
    for ref, comp in sorted(netlist.components.items()):
        if (
            "button" in comp.role.lower()
            or "sw_" in comp.symbol.lower()
            or ref.upper() in {"BOOT", "RESET", "RST"}
        ):
            steps.append(
                {
                    "id": f"fn-btn-{_sanitize_id(ref)}",
                    "phase": "functional",
                    "power_off": False,
                    "title": f"Test tactile button {ref} ({comp.value or comp.role})",
                    "expected": "Clean continuity/logic transition on press",
                    "unit": "",
                    "probe_pos": {"ref": ref, "pin": None, "label": ref, "is_tp": False},
                    "probe_neg": None,
                }
            )
    for blk_id, blk in netlist.functional_blocks.items():
        steps.append(
            {
                "id": f"fn-blk-{_sanitize_id(blk_id)}",
                "phase": "functional",
                "power_off": False,
                "title": f"{blk_id}: {blk.title}",
                "expected": blk.description,
                "unit": "",
                "probe_pos": None,
                "probe_neg": None,
            }
        )

    return {
        "version": "1.0",
        "project": netlist.project,
        "steps": steps,
    }


def write_bringup_guide(
    workspace_dir: Path,
    netlist: Netlist,
    constraints: BoardConstraints | None = None,
) -> Path:
    """Write deterministic `docs/bringup.md` and structured `docs/bringup.json`."""
    docs_dir = Path(workspace_dir) / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    out_path = docs_dir / "bringup.md"
    json_path = docs_dir / "bringup.json"

    plan = build_bringup_plan(netlist, constraints)
    json_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")

    gnd_probe = _probe_label("GND", netlist)
    rail_items = list(netlist.power_rails.items())
    ordered_rails = sorted(
        rail_items,
        key=lambda kv: (0 if kv[1].type.lower() == "input" else 1, -kv[1].nominal_v, kv[0]),
    )

    lines: list[str] = [
        f"# Hardware Bring-Up Checklist: {netlist.project}",
        "",
        "Perform all **Power Off** checks before applying any voltage to the board.",
        "",
        "## 1. Visual Inspection (Power Off)",
        "",
        "- [ ] Check fine-pitch ICs and USB/board-edge connectors for solder bridges or tombstones.",
        "- [ ] Verify orientation of all ICs (pin 1 dot), diodes/LEDs, and polarized capacitors.",
        "- [ ] Confirm mounting holes and board edges are free of stray solder or copper debris.",
        "",
        "## 2. Continuity & Resistance Checks (Power Off — Multimeter)",
        "",
        "Set multimeter to **resistance (Ω) / continuity**.",
        "",
    ]

    if ordered_rails:
        lines.extend(
            [
                "### Power Rails vs Ground",
                "",
                "| Check | Net | Probe (+) | Probe (-) | Expected (Power Off) |",
                "| :---: | :--- | :--- | :--- | :--- |",
            ]
        )
        for rail_name, rail_spec in ordered_rails:
            probe_p = _probe_label(rail_name, netlist)
            lines.append(
                f"| [ ] | `{rail_name}` ({rail_spec.nominal_v:g} V) | {probe_p} | {gnd_probe} | "
                "No dead short (> 100 Ω; bulk caps may charge slowly) |"
            )
        lines.append("")

        if len(ordered_rails) >= 2:
            lines.extend(
                [
                    "### Rail-to-Rail Isolation",
                    "",
                    "| Check | Rail A | Rail B | Probe A | Probe B | Expected |",
                    "| :---: | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for idx, (ra, _) in enumerate(ordered_rails):
                for rb, _ in ordered_rails[idx + 1 :]:
                    lines.append(
                        f"| [ ] | `{ra}` | `{rb}` | {_probe_label(ra, netlist)} | "
                        f"{_probe_label(rb, netlist)} | No short between rails |"
                    )
            lines.append("")

    diff_pairs = constraints.differential_pairs if constraints is not None else []
    if diff_pairs:
        lines.extend(
            [
                "### Differential Pairs",
                "",
                "| Check | Pair | Probe A | Probe B | Expected (Power Off) |",
                "| :---: | :--- | :--- | :--- | :--- |",
            ]
        )
        for pair in diff_pairs:
            lines.append(
                f"| [ ] | `{pair.p}` / `{pair.n}` | {_probe_label(pair.p, netlist)} | "
                f"{_probe_label(pair.n, netlist)} | No short to {gnd_probe} or between P/N (~120 Ω if CAN terminated) |"
            )
        lines.append("")

    lines.extend(
        [
            "## 3. Current-Limited Power-On (Lab Supply)",
            "",
            "- [ ] Set bench power supply current limit to **50–100 mA** before connecting input power.",
            "- [ ] Power on and confirm board is not hitting current limit immediately.",
            "",
        ]
    )

    if ordered_rails:
        lines.extend(
            [
                "| Check | Rail | Type | Probe (+) | Probe (-) | Expected Voltage (±5%) |",
                "| :---: | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for rail_name, rail_spec in ordered_rails:
            vmin = rail_spec.nominal_v * 0.95
            vmax = rail_spec.nominal_v * 1.05
            lines.append(
                f"| [ ] | `{rail_name}` | `{rail_spec.type}` | {_probe_label(rail_name, netlist)} | "
                f"{gnd_probe} | **{vmin:.2f} V – {vmax:.2f} V** (nom. {rail_spec.nominal_v:g} V) |"
            )
        lines.append("")

    leds = [
        (ref, comp.value or comp.role)
        for ref, comp in sorted(netlist.components.items())
        if "led" in comp.symbol.lower() or "led" in comp.role.lower()
    ]
    buttons = [
        (ref, comp.value or comp.role)
        for ref, comp in sorted(netlist.components.items())
        if "button" in comp.role.lower()
        or "sw_" in comp.symbol.lower()
        or ref.upper() in {"BOOT", "RESET", "RST"}
    ]

    if leds or buttons or netlist.functional_blocks:
        lines.extend(["## 4. Initial Functional Checks", ""])
        for ref, desc in leds:
            lines.append(f"- [ ] Verify LED `{ref}` ({desc}) behavior as expected.")
        for ref, desc in buttons:
            lines.append(f"- [ ] Test tactile button `{ref}` ({desc}) continuity/logic transition.")
        for blk_id, blk in netlist.functional_blocks.items():
            lines.append(f"- [ ] Verify `{blk_id}` ({blk.title}): {blk.description}")
        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path
