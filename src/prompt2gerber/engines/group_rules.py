"""Deterministic component-group and electrical sanity rules for `netlist.json`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from prompt2gerber.schemas import ComponentDefinition, Netlist, load_component_db


@dataclass(frozen=True)
class GroupIssue:
    """Single rule finding emitted by component-group validation."""

    severity: str  # "error" or "warning"
    rule: str
    message: str
    components: list[str] = field(default_factory=list)
    rule_id: str | None = None


@dataclass(frozen=True)
class GroupValidationReport:
    """Summary of deterministic component-group validation."""

    ok: bool
    errors: list[GroupIssue]
    warnings: list[GroupIssue]


_IC_ROLES = {"mcu", "soc", "ic", "transceiver", "regulator", "buck", "ldo"}
_CAP_ROLES = {"decoupling", "bulk_cap", "capacitor"}


def validate_component_groups(
    netlist: Netlist,
    component_db: dict[str, ComponentDefinition] | None = None,
) -> GroupValidationReport:
    """Validate power rails, decoupling capacitors, pull-ups, and DB ratings on `Netlist`."""
    db = component_db if component_db is not None else load_component_db()
    errors: list[GroupIssue] = []
    warnings: list[GroupIssue] = []

    # 1. Power rail bounds (KB: power-006)
    for rail_name, rail in netlist.power_rails.items():
        if rail.nominal_v == 0:
            errors.append(
                GroupIssue(
                    severity="error",
                    rule="power_rail_voltage",
                    rule_id="power-006",
                    message=f"Power rail '{rail_name}' has zero nominal_v={rail.nominal_v}.",
                )
            )
        if rail.max_v is not None and abs(rail.nominal_v) > abs(rail.max_v):
            errors.append(
                GroupIssue(
                    severity="error",
                    rule="power_rail_overvoltage",
                    rule_id="power-006",
                    message=(
                        f"Power rail '{rail_name}' nominal_v={rail.nominal_v}V exceeds "
                        f"max_v={rail.max_v}V."
                    ),
                )
            )

    # Index nets per component
    nets_by_ref: dict[str, set[str]] = {ref: set() for ref in netlist.components}
    refs_by_net: dict[str, set[str]] = {}
    for net in netlist.nets:
        refs = {conn.ref for conn in net.connections}
        refs_by_net[net.name] = refs
        for ref in refs:
            nets_by_ref.setdefault(ref, set()).add(net.name)

    # 2. IC decoupling check on declared power rails
    decoupling_refs = {
        ref
        for ref, comp in netlist.components.items()
        if comp.role.lower() in _CAP_ROLES
    }
    for ref, comp in netlist.components.items():
        if comp.role.lower() not in _IC_ROLES:
            continue
        ic_power_nets = nets_by_ref.get(ref, set()) & set(netlist.power_rails.keys())
        for p_net in sorted(ic_power_nets):
            has_cap = any(cap_ref in refs_by_net.get(p_net, set()) for cap_ref in decoupling_refs)
            if not has_cap:
                warnings.append(
                    GroupIssue(
                        severity="warning",
                        rule="missing_decoupling",
                        rule_id="power-001",
                        message=f"IC '{ref}' on power rail '{p_net}' has no decoupling capacitor.",
                        components=[ref],
                    )
                )

    # 3. I2C pull-up check
    for net_name, refs in refs_by_net.items():
        upper = net_name.upper()
        is_i2c = bool(
            re.search(r"(?:^|_)SDA(?:$|_|\d)", upper)
            or re.search(r"(?:^|_)SCL(?:$|_|\d)", upper)
        )
        if is_i2c and len(refs) >= 2:
            has_resistor = any(
                netlist.components[r].symbol.endswith(":R")
                or netlist.components[r].role.lower() in {"pullup", "resistor"}
                for r in refs
                if r in netlist.components
            )
            if not has_resistor:
                warnings.append(
                    GroupIssue(
                        severity="warning",
                        rule="i2c_pullup",
                        rule_id="if-005",
                        message=f"I2C net '{net_name}' has no pull-up resistor attached.",
                        components=sorted(refs),
                    )
                )

    # 4. Component DB voltage rating cross-check
    for ref, comp in netlist.components.items():
        if not comp.mpn or comp.mpn not in db:
            continue
        db_comp = db[comp.mpn]
        vdd_max = db_comp.ratings.get("vdd_max_v")
        if vdd_max is not None:
            for p_net in nets_by_ref.get(ref, set()) & set(netlist.power_rails.keys()):
                rail_v = netlist.power_rails[p_net].nominal_v
                if rail_v > float(vdd_max):
                    errors.append(
                        GroupIssue(
                            severity="error",
                            rule="component_overvoltage",
                            rule_id="power-006",
                            message=(
                                f"Component '{ref}' ({comp.mpn}, vdd_max={vdd_max}V) is "
                                f"connected to '{p_net}' ({rail_v}V)."
                            ),
                            components=[ref],
                        )
                    )

    # 5. Hardware bring-up test-point check on GND and declared power rails
    tp_refs = {
        ref
        for ref, comp in netlist.components.items()
        if comp.role.lower() in {"test_point", "testpoint", "tp"}
        or "testpoint" in comp.symbol.lower()
        or "testpoint" in comp.footprint.lower()
        or ref.upper().startswith("TP")
    }
    for rail_name in sorted({"GND"} | set(netlist.power_rails.keys())):
        rail_refs = refs_by_net.get(rail_name)
        if not rail_refs:
            continue
        if not (rail_refs & tp_refs):
            warnings.append(
                GroupIssue(
                    severity="warning",
                    rule="missing_test_point",
                    rule_id="dfm-006",
                    message=(
                        f"Net '{rail_name}' has no test point (Connector:TestPoint) "
                        "for hardware bring-up probing."
                    ),
                )
            )

    return GroupValidationReport(
        ok=(len(errors) == 0),
        errors=errors,
        warnings=warnings,
    )
