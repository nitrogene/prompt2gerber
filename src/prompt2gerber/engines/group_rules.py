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

    # 6. Validated reference_circuits compliance check (`rules-001` / `power-001`)
    warnings.extend(check_reference_circuit_compliance(netlist, db))

    return GroupValidationReport(
        ok=(len(errors) == 0),
        errors=errors,
        warnings=warnings,
    )


_SELF_REF_DESIGNATORS = {"U1", "IC1", "SELF"}
_NC_PIN_NAMES = {"NC", "DNC", "NU", "RESERVED"}


def _component_matches_kind(ref: str, role: str, symbol: str, kind: str) -> bool:
    """Return True if a netlist component matches a `ReferenceCircuitPart.kind` category."""
    k = kind.strip().lower()
    r = role.strip().lower()
    s = symbol.strip().lower()
    ref_u = ref.strip().upper()
    if k in {"capacitor", "cap"}:
        return r in _CAP_ROLES or s.endswith((":c", ":c_small", ":c_polarized")) or ref_u.startswith("C")
    if k in {"resistor", "res"}:
        return r in {"resistor", "pullup", "pulldown", "termination", "feedback"} or s.endswith((":r", ":r_small")) or ref_u.startswith("R")
    if k in {"inductor", "choke"}:
        return r in {"inductor", "choke", "filter"} or s.endswith((":l", ":l_small")) or ref_u.startswith("L")
    if k in {"diode", "schottky", "zener", "tvs", "led"}:
        return r in {"diode", "schottky", "zener", "tvs", "esd", "led"} or ":d" in s or "diode" in s or ref_u.startswith("D")
    if k in {"ferrite", "ferrite_bead", "bead"}:
        return r in {"ferrite", "ferrite_bead", "bead", "filter"} or "ferrite" in s or ref_u.startswith(("FB", "L"))
    if k in {"crystal", "oscillator"}:
        return r in {"crystal", "oscillator", "clock"} or "crystal" in s or ref_u.startswith(("Y", "X"))
    return k in r or k in s


def _resolve_ic_pin_net(
    pin_tok: str,
    actual_pins: dict[str, str],
    pin_aliases: dict[str, set[str]],
) -> str | None:
    key = pin_tok.strip().upper()
    if key in actual_pins:
        return actual_pins[key]
    for alias in pin_aliases.get(key, set()):
        if alias in actual_pins:
            return actual_pins[alias]
    return None


def check_reference_circuit_compliance(
    netlist: Netlist,
    component_db: dict[str, ComponentDefinition] | None = None,
) -> list[GroupIssue]:
    """Verify `netlist.json` satisfies validated (`cross_verified` / `human_verified` / `hardware_verified`) `reference_circuits`."""
    db = component_db if component_db is not None else load_component_db()
    if not db:
        return []
    db_by_upper = {mpn.upper(): comp for mpn, comp in db.items()}

    # Index actual connections per component pin and components per net
    comp_pin_to_net: dict[str, dict[str, str]] = {}
    comps_on_net: dict[str, set[str]] = {}
    for net in netlist.nets:
        net_refs = comps_on_net.setdefault(net.name, set())
        for conn in net.connections:
            net_refs.add(conn.ref)
            comp_pin_to_net.setdefault(conn.ref, {})[str(conn.pin).strip().upper()] = net.name

    issues: list[GroupIssue] = []
    for ref, comp in netlist.components.items():
        if not comp.mpn:
            continue
        db_comp = db_by_upper.get(comp.mpn.strip().upper())
        if db_comp is None or db_comp.verification_tier == "ai_extracted" or not db_comp.reference_circuits:
            continue

        # Build pin-number <-> pin-name alias map for this IC
        pin_aliases: dict[str, set[str]] = {}
        nc_tokens: set[str] = set()
        for p in db_comp.pins:
            pnum = str(p.number).strip().upper()
            pname = p.name.strip().upper()
            tokens = {pnum, pname}
            pin_aliases[pnum] = tokens
            pin_aliases[pname] = tokens
            if pname in _NC_PIN_NAMES:
                nc_tokens |= tokens

        actual_pins = comp_pin_to_net.get(ref, {})

        # Evaluate each reference circuit variant and pick the closest-matching one
        best_rc_issues: list[GroupIssue] | None = None
        for rc in db_comp.reference_circuits:
            rc_issues: list[GroupIssue] = []
            part_by_ref = {p.ref.strip(): p for p in rc.parts}

            # Map each reference net to the IC pin(s) and required part(s) on it
            seen_missing_pins: set[str] = set()
            for rnet in rc.nets:
                ic_pins_in_rnet: list[str] = []
                req_parts_in_rnet: list[tuple[str, str, str]] = []
                for ep in rnet.connections:
                    if "." not in ep:
                        continue
                    ep_ref, ep_pin = (s.strip() for s in ep.split(".", 1))
                    if ep_ref.upper() in _SELF_REF_DESIGNATORS:
                        ic_pins_in_rnet.append(ep_pin)
                    elif ep_ref in part_by_ref and part_by_ref[ep_ref].required:
                        pt = part_by_ref[ep_ref]
                        req_parts_in_rnet.append((pt.ref, pt.kind, pt.value))

                resolved_nets_for_rnet: list[str] = []
                for ic_pin in ic_pins_in_rnet:
                    if ic_pin.upper() in nc_tokens:
                        continue
                    actual_net = _resolve_ic_pin_net(ic_pin, actual_pins, pin_aliases)
                    if actual_net is None:
                        if ic_pin.upper() not in seen_missing_pins:
                            seen_missing_pins.add(ic_pin.upper())
                            rc_issues.append(
                                GroupIssue(
                                    severity="warning",
                                    rule="reference_circuit_unconnected_pin",
                                    rule_id="rules-001",
                                    message=(
                                        f"Component '{ref}' ({db_comp.mpn}) leaves mandatory pin '{ic_pin}' "
                                        f"unconnected per validated reference circuit '{rc.id}' (p.{rc.source.page})."
                                    ),
                                    components=[ref],
                                )
                            )
                    else:
                        resolved_nets_for_rnet.append(actual_net)

                if resolved_nets_for_rnet and req_parts_in_rnet:
                    # Check that each required external part kind appears on at least one of these nets
                    attached_peers = {
                        peer
                        for nname in resolved_nets_for_rnet
                        for peer in comps_on_net.get(nname, set())
                        if peer != ref and peer in netlist.components
                    }
                    for pt_ref, pt_kind, pt_val in req_parts_in_rnet:
                        matched = any(
                            _component_matches_kind(
                                peer,
                                netlist.components[peer].role,
                                netlist.components[peer].symbol,
                                pt_kind,
                            )
                            for peer in attached_peers
                        )
                        if not matched:
                            rc_issues.append(
                                GroupIssue(
                                    severity="warning",
                                    rule="reference_circuit_missing_part",
                                    rule_id="power-001" if pt_kind.lower() in {"capacitor", "cap"} else "rules-001",
                                    message=(
                                        f"Component '{ref}' ({db_comp.mpn}) is missing required {pt_kind} "
                                        f"'{pt_ref}' ({pt_val}) on net '{resolved_nets_for_rnet[0]}' "
                                        f"per validated reference circuit '{rc.id}' (p.{rc.source.page})."
                                    ),
                                    components=[ref],
                                )
                            )

            if best_rc_issues is None or len(rc_issues) < len(best_rc_issues):
                best_rc_issues = rc_issues

        if best_rc_issues:
            issues.extend(best_rc_issues)

    return issues
