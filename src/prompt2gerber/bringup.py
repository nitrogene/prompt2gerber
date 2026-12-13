"""Deterministic hardware bring-up checklist generator (`fab/reports/bringup.md`).

KB reference: `dfm-006` (TestPoint probes on GND and power rails).
"""

from __future__ import annotations

from pathlib import Path

from prompt2gerber.schemas import BoardConstraints, Netlist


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


def _probe_label(net_name: str, netlist: Netlist) -> str:
    """Return preferred probe label (`TP_*` if present, else fallback `<ref>.<pin>`)."""
    for net in netlist.nets:
        if net.name != net_name or not net.connections:
            continue
        tps = [c.ref for c in net.connections if _is_test_point(c.ref, netlist)]
        if tps:
            return f"`{tps[0]}`"
        first = net.connections[0]
        return f"`{first.ref}.{first.pin}` (no TP)"
    return f"`{net_name}`"


def write_bringup_guide(
    workspace_dir: Path,
    netlist: Netlist,
    constraints: BoardConstraints | None = None,
) -> Path:
    """Write a deterministic `fab/reports/bringup.md` hardware bring-up checklist."""
    reports_dir = Path(workspace_dir) / "fab" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_path = reports_dir / "bringup.md"

    gnd_probe = _probe_label("GND", netlist)
    rail_items = list(netlist.power_rails.items())
    # Order input rails first, then regulators (buck/ldo/etc.)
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
        if "button" in comp.role.lower() or "sw_" in comp.symbol.lower() or ref.upper() in {"BOOT", "RESET", "RST"}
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
