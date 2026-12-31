"""Reference circuit block (hard macro) expansion, layer remapping, and rigid placement engine.

KB references:
- `power-004`: SMPS hot-loop minimization (tight CIN/IC/diode/inductor cluster, FB away from SW).
- `power-005`: Thermal via stitching under exposed pads.
- `power-007`: TPS54331 Type II loop compensation & phase margin target.
- `stackup-003`: Standard 2L/4L/6L stackup ordering & adjacent GND reference planes.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prompt2gerber.engines.analog.buck_compensation import (
    design_closed_form,
    find_nearest_standard,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
    rotate_vector,
)
from prompt2gerber.schemas.block_db import (
    BlockDefinition,
    BlockVariantSpec,
    load_block_db,
    resolve_block,
)
from prompt2gerber.schemas.constraints import AnchorPlacement, BoardConstraints
from prompt2gerber.schemas.netlist import (
    BlockInstanceSpec,
    ComponentSpec,
    FunctionalBlock,
    NetConnection,
    Netlist,
    NetSpec,
)

MACRO_PROXY_PREFIX = "__MACRO__"

_STANDARD_INDUCTORS_UH = [1.0, 1.5, 2.2, 3.3, 4.7, 6.8, 10.0, 15.0, 22.0, 33.0, 47.0, 68.0, 100.0]


# ---------------------------------------------------------------------------
# Minimal KiCad S-expression parser for `.kicad_pcb` block fragments
# ---------------------------------------------------------------------------


def parse_sexpr(text: str) -> list[Any]:
    """Parse a KiCad S-expression file into nested Python lists and strings."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch in ("(", ")"):
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in ("(", ")"):
                j += 1
            tokens.append(text[i:j])
            i = j

    stack: list[list[Any]] = [[]]
    for tok in tokens:
        if tok == "(":
            new_list: list[Any] = []
            stack[-1].append(new_list)
            stack.append(new_list)
        elif tok == ")":
            if len(stack) > 1:
                stack.pop()
        else:
            if tok.startswith('"') and tok.endswith('"') and len(tok) >= 2:
                stack[-1].append(tok[1:-1])
            else:
                stack[-1].append(tok)
    return stack[0]


def _find_child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def _find_children(node: list[Any], tag: str) -> list[list[Any]]:
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


# ---------------------------------------------------------------------------
# Parsed PCB fragment geometry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MacroFootprint:
    """Component placement inside a block's local coordinate frame."""

    local_ref: str
    footprint: str
    x_mm: float
    y_mm: float
    rot_deg: float
    layer: str = "F.Cu"


@dataclass(frozen=True)
class MacroTrack:
    """Pre-routed copper track segment inside a block."""

    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    width_mm: float
    layer: str
    net_name: str
    locked: bool = True


@dataclass(frozen=True)
class MacroVia:
    """Pre-routed through-hole via inside a block."""

    x_mm: float
    y_mm: float
    diameter_mm: float
    drill_mm: float
    net_name: str
    locked: bool = True


@dataclass(frozen=True)
class MacroZone:
    """Pre-routed copper pour zone (e.g. compact SW/PH polygon) inside a block."""

    net_name: str
    layer: str
    points_mm: list[tuple[float, float]]
    locked: bool = True


@dataclass(frozen=True)
class MacroKeepout:
    """Keepout zone (e.g. anti-routing under inductor / hot-loop REF_GND)."""

    layer: str
    points_mm: list[tuple[float, float]]
    no_tracks: bool = True
    no_vias: bool = False
    no_pour: bool = False


@dataclass(frozen=True)
class BlockPcbFragment:
    """Parsed layout geometry from a KiCad 10 `.kicad_block/*.kicad_pcb` file."""

    footprints: dict[str, MacroFootprint]
    tracks: list[MacroTrack]
    vias: list[MacroVia]
    zones: list[MacroZone]
    keepouts: list[MacroKeepout]
    bbox_mm: tuple[float, float, float, float]


def parse_block_pcb_fragment(pcb_path: Path) -> BlockPcbFragment:
    """Parse footprints, tracks, vias, zones, and keepouts from a `.kicad_pcb` fragment."""
    roots = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    board = next((r for r in roots if isinstance(r, list) and r and r[0] == "kicad_pcb"), None)
    if board is None:
        raise ValueError(f"Invalid KiCad PCB block file (missing kicad_pcb root): {pcb_path}")

    net_id_to_name: dict[int, str] = {}
    for net_node in _find_children(board, "net"):
        if len(net_node) >= 3:
            try:
                net_id_to_name[int(net_node[1])] = str(net_node[2])
            except ValueError:
                continue

    footprints: dict[str, MacroFootprint] = {}
    xs: list[float] = []
    ys: list[float] = []

    for fp_node in _find_children(board, "footprint"):
        fp_id = str(fp_node[1]) if len(fp_node) > 1 else ""
        at_node = _find_child(fp_node, "at")
        layer_node = _find_child(fp_node, "layer")
        fx = float(at_node[1]) if at_node and len(at_node) > 1 else 0.0
        fy = float(at_node[2]) if at_node and len(at_node) > 2 else 0.0
        frot = float(at_node[3]) if at_node and len(at_node) > 3 else 0.0
        flayer = str(layer_node[1]) if layer_node and len(layer_node) > 1 else "F.Cu"

        local_ref = ""
        for prop in _find_children(fp_node, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                local_ref = str(prop[2])
                break
        if not local_ref:
            for txt in _find_children(fp_node, "fp_text"):
                if len(txt) >= 3 and str(txt[1]) == "reference":
                    local_ref = str(txt[2])
                    break
        if not local_ref:
            continue

        footprints[local_ref] = MacroFootprint(
            local_ref=local_ref,
            footprint=fp_id,
            x_mm=fx,
            y_mm=fy,
            rot_deg=frot,
            layer=flayer,
        )
        xs.extend([fx - 1.5, fx + 1.5])
        ys.extend([fy - 1.5, fy + 1.5])

    tracks: list[MacroTrack] = []
    for seg in _find_children(board, "segment"):
        start = _find_child(seg, "start")
        end = _find_child(seg, "end")
        width = _find_child(seg, "width")
        layer = _find_child(seg, "layer")
        seg_net_node = _find_child(seg, "net")
        if not (start and end and width and layer):
            continue
        x1, y1 = float(start[1]), float(start[2])
        x2, y2 = float(end[1]), float(end[2])
        w = float(width[1])
        lyr = str(layer[1])
        net_name = ""
        if seg_net_node and len(seg_net_node) > 1:
            try:
                net_name = net_id_to_name.get(int(seg_net_node[1]), str(seg_net_node[1]))
            except ValueError:
                net_name = str(seg_net_node[1])
        tracks.append(
            MacroTrack(
                x1_mm=x1,
                y1_mm=y1,
                x2_mm=x2,
                y2_mm=y2,
                width_mm=w,
                layer=lyr,
                net_name=net_name,
                locked=True,
            )
        )
        hw = w / 2.0
        xs.extend([min(x1, x2) - hw, max(x1, x2) + hw])
        ys.extend([min(y1, y2) - hw, max(y1, y2) + hw])

    vias: list[MacroVia] = []
    for via in _find_children(board, "via"):
        at_node = _find_child(via, "at")
        size_node = _find_child(via, "size")
        drill_node = _find_child(via, "drill")
        via_net_node = _find_child(via, "net")
        if not (at_node and size_node and drill_node):
            continue
        vx, vy = float(at_node[1]), float(at_node[2])
        diam = float(size_node[1])
        drill = float(drill_node[1])
        net_name = ""
        if via_net_node and len(via_net_node) > 1:
            try:
                net_name = net_id_to_name.get(int(via_net_node[1]), str(via_net_node[1]))
            except ValueError:
                net_name = str(via_net_node[1])
        vias.append(
            MacroVia(
                x_mm=vx,
                y_mm=vy,
                diameter_mm=diam,
                drill_mm=drill,
                net_name=net_name,
                locked=True,
            )
        )
        r = diam / 2.0
        xs.extend([vx - r, vx + r])
        ys.extend([vy - r, vy + r])

    zones: list[MacroZone] = []
    keepouts: list[MacroKeepout] = []
    for zn in _find_children(board, "zone"):
        layer_node = _find_child(zn, "layer")
        layers_node = _find_child(zn, "layers")
        target_layers: list[str] = []
        if layer_node and len(layer_node) > 1:
            target_layers = [str(layer_node[1])]
        elif layers_node and len(layers_node) > 1:
            target_layers = [str(x) for x in layers_node[1:]]
        poly = _find_child(zn, "polygon")
        pts_node = _find_child(poly, "pts") if poly else None
        pts: list[tuple[float, float]] = []
        if pts_node:
            for xy in _find_children(pts_node, "xy"):
                if len(xy) >= 3:
                    px, py = float(xy[1]), float(xy[2])
                    pts.append((px, py))
                    xs.append(px)
                    ys.append(py)
        if not pts or not target_layers:
            continue

        ko = _find_child(zn, "keepout")
        if ko is not None:
            tracks_ko = _find_child(ko, "tracks")
            vias_ko = _find_child(ko, "vias")
            pour_ko = _find_child(ko, "copperpour")
            for lyr in target_layers:
                keepouts.append(
                    MacroKeepout(
                        layer=lyr,
                        points_mm=list(pts),
                        no_tracks=(tracks_ko is not None and len(tracks_ko) > 1 and tracks_ko[1] == "not_allowed"),
                        no_vias=(vias_ko is not None and len(vias_ko) > 1 and vias_ko[1] == "not_allowed"),
                        no_pour=(pour_ko is not None and len(pour_ko) > 1 and pour_ko[1] == "not_allowed"),
                    )
                )
        else:
            net_name_node = _find_child(zn, "net_name")
            zone_net_node = _find_child(zn, "net")
            z_net = ""
            if net_name_node and len(net_name_node) > 1:
                z_net = str(net_name_node[1])
            elif zone_net_node and len(zone_net_node) > 1:
                try:
                    z_net = net_id_to_name.get(int(zone_net_node[1]), str(zone_net_node[1]))
                except ValueError:
                    z_net = str(zone_net_node[1])
            for lyr in target_layers:
                zones.append(MacroZone(net_name=z_net, layer=lyr, points_mm=list(pts), locked=True))

    bbox = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else (0.0, 0.0, 0.0, 0.0)
    return BlockPcbFragment(
        footprints=footprints,
        tracks=tracks,
        vias=vias,
        zones=zones,
        keepouts=keepouts,
        bbox_mm=bbox,
    )


# ---------------------------------------------------------------------------
# Parametric sizing calculators
# ---------------------------------------------------------------------------


def _format_ohms(ohms: float) -> str:
    if ohms >= 1e6:
        val = ohms / 1e6
        return f"{val:.3g}M"
    if ohms >= 1e3:
        val = ohms / 1e3
        return f"{val:.3g}k"
    return f"{ohms:.3g}"


def _format_farads(farads: float) -> str:
    if farads >= 1e-6:
        return f"{farads * 1e6:.3g}uF"
    if farads >= 1e-9:
        return f"{farads * 1e9:.3g}nF"
    return f"{farads * 1e12:.3g}pF"


def _calc_tps54331_buck(params: dict[str, Any]) -> dict[str, str]:
    """Deterministic component value sizing for `power/tps54331_buck` (KB: `power-007`)."""
    vin = float(params.get("vin_v", 12.0))
    vout = float(params.get("vout_v", 5.0))
    iout = float(params.get("iout_a", 2.0))
    cout_eff_uf = float(params.get("cout_eff_uf", 22.0))

    if not (3.5 <= vin <= 28.0):
        raise ValueError(f"TPS54331 vin_v={vin}V out of datasheet range [3.5V, 28.0V].")
    if not (0.8 <= vout <= 25.0):
        raise ValueError(f"TPS54331 vout_v={vout}V out of datasheet range [0.8V, 25.0V].")
    if vin <= vout + 0.5:
        raise ValueError(f"TPS54331 requires vin_v ({vin}V) > vout_v + 0.5V ({vout + 0.5}V).")
    if not (0.05 <= iout <= 3.0):
        raise ValueError(f"TPS54331 iout_a={iout}A out of datasheet range [0.05A, 3.0A].")

    # Feedback divider: Vref = 0.8V, R_FB2 = 10.0k (E96)
    r_fb2 = 10_000.0
    r_fb1_ideal = r_fb2 * (vout / 0.8 - 1.0)
    r_fb1 = find_nearest_standard(max(100.0, r_fb1_ideal))

    # Inductor sizing (TI SLVS839H Eq. 11, K_IND = 0.3, f_sw = 570 kHz)
    k_ind = 0.3
    l_ideal_uh = ((vout * (vin - vout)) / (vin * k_ind * max(iout, 0.25) * 570e3)) * 1e6
    l_std_uh = next((v for v in _STANDARD_INDUCTORS_UH if v >= l_ideal_uh), _STANDARD_INDUCTORS_UH[-1])
    l_std_uh = max(4.7, l_std_uh)

    # Type II compensation via existing deterministic engine (`power-007`)
    comp = design_closed_form(
        vout=vout,
        cout_effective=cout_eff_uf * 1e-6,
        io_max=iout,
    )

    return {
        "R_FB1": _format_ohms(r_fb1),
        "R_FB2": _format_ohms(r_fb2),
        "L1": f"{l_std_uh:g}uH",
        "R_COMP": _format_ohms(comp.rz_e96),
        "C_COMP1": _format_farads(comp.cz_e96),
        "C_COMP2": _format_farads(comp.cp_e96),
    }


_CALCULATORS: dict[str, Callable[[dict[str, Any]], dict[str, str]]] = {
    "tps54331_buck": _calc_tps54331_buck,
}


# ---------------------------------------------------------------------------
# Layer stackup resolution & role remapping (`stackup-003`)
# ---------------------------------------------------------------------------


def resolve_board_stackup_roles(
    layers: int,
    stackup: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return mapping `{kicad_layer_name: semantic_role}` for the target board (`stackup-003`).

    Roles are one of: `"SIG"`, `"GND"`, `"PWR"`.
    """
    if layers <= 1:
        default_order: dict[str, str] = {"F.Cu": "SIG"}
    elif layers == 2:
        default_order = {"F.Cu": "SIG", "B.Cu": "GND"}
    elif layers == 4:
        default_order = {
            "F.Cu": "SIG",
            "In1.Cu": "GND",
            "In2.Cu": "PWR",
            "B.Cu": "SIG",
        }
    elif layers == 6:
        default_order = {
            "F.Cu": "SIG",
            "In1.Cu": "GND",
            "In2.Cu": "SIG",
            "In3.Cu": "SIG",
            "In4.Cu": "PWR",
            "B.Cu": "SIG",
        }
    else:
        default_order = {"F.Cu": "SIG", "In1.Cu": "GND"}
        for idx in range(2, layers - 2):
            default_order[f"In{idx}.Cu"] = "SIG"
        default_order[f"In{layers - 2}.Cu"] = "PWR"
        default_order["B.Cu"] = "SIG"

    if not stackup:
        return default_order

    # Support explicit layer-role map: {"In1.Cu": "PWR", "In2.Cu": "GND"}
    # or ordered list: {"layers": ["SIG", "PWR", "GND", "SIG"]}
    resolved = dict(default_order)
    layer_names = list(default_order.keys())

    if isinstance(stackup.get("layers"), list):
        for idx, role_raw in enumerate(stackup["layers"]):
            if idx < len(layer_names):
                resolved[layer_names[idx]] = _normalize_stackup_role(str(role_raw))
    else:
        for key, val in stackup.items():
            if key in resolved and isinstance(val, str):
                resolved[key] = _normalize_stackup_role(val)
    return resolved


def _normalize_stackup_role(raw: str) -> str:
    upper = raw.strip().upper()
    if "GND" in upper or "GROUND" in upper:
        return "GND"
    if "PWR" in upper or "POWER" in upper or "VCC" in upper:
        return "PWR"
    return "SIG"


def select_block_variant(
    block: BlockDefinition,
    board_layers: int,
    explicit_variant: str | None = None,
) -> tuple[str, BlockVariantSpec]:
    """Select the most specific compatible layout variant for `board_layers`."""
    if not block.variants:
        raise ValueError(f"Reference block '{block.id}' has no layout variants defined.")

    if explicit_variant is not None:
        if explicit_variant not in block.variants:
            avail = ", ".join(sorted(block.variants.keys()))
            raise ValueError(
                f"Reference block '{block.id}' has no variant '{explicit_variant}' (available: {avail})."
            )
        var = block.variants[explicit_variant]
        if board_layers < var.min_layers:
            raise ValueError(
                f"Reference block '{block.id}' variant '{explicit_variant}' requires "
                f"min_layers >= {var.min_layers}, but board has {board_layers} layer(s)."
            )
        return explicit_variant, var

    # Prefer exact `preferred_layers` match, then highest `min_layers <= board_layers`
    compatible = [
        (name, spec)
        for name, spec in block.variants.items()
        if spec.min_layers <= board_layers
    ]
    if not compatible:
        min_req = min(v.min_layers for v in block.variants.values())
        raise ValueError(
            f"Reference block '{block.id}' requires at least {min_req} layers, "
            f"but board is configured with {board_layers} layer(s)."
        )

    compatible.sort(
        key=lambda item: (
            1 if board_layers in item[1].preferred_layers else 0,
            item[1].min_layers,
            0 if item[0] == "default" else 1,
        ),
        reverse=True,
    )
    return compatible[0]


def resolve_block_layers(
    block: BlockDefinition,
    variant: BlockVariantSpec,
    board_layers: int,
    board_stackup: dict[str, Any] | None = None,
    side: str = "top",
) -> tuple[dict[str, str], list[str], list[str]]:
    """Map block-local copper layer names & symbolic roles to target board copper layers.

    Returns `(layer_map, warnings, errors)`.
    """
    warnings: list[str] = []
    errors: list[str] = []

    if side == "bottom" and not variant.allow_bottom_flip:
        errors.append(
            f"Reference block '{block.id}' does not allow bottom-side placement (allow_bottom_flip=False)."
        )

    if board_layers < variant.min_layers:
        errors.append(
            f"Reference block '{block.id}' requires >= {variant.min_layers} layers "
            f"(board has {board_layers})."
        )
        return {}, warnings, errors

    stack_roles = resolve_board_stackup_roles(board_layers, board_stackup)
    ordered_layers = list(stack_roles.keys())

    top_sig = "B.Cu" if side == "bottom" else "F.Cu"
    bot_sig = "F.Cu" if side == "bottom" else "B.Cu"

    # Layer immediately adjacent to the mounting side (`F.Cu` -> `In1.Cu` or `B.Cu`; `B.Cu` -> `In(N-2).Cu` or `F.Cu`)
    if board_layers <= 1:
        adjacent_layer = "F.Cu"
    elif side == "bottom":
        adjacent_layer = ordered_layers[-2]
    else:
        adjacent_layer = ordered_layers[1]

    adjacent_is_gnd = stack_roles.get(adjacent_layer) == "GND"
    gnd_layers = [lyr for lyr, role in stack_roles.items() if role == "GND"]
    pwr_layers = [lyr for lyr, role in stack_roles.items() if role == "PWR"]

    adj_gnd = adjacent_layer if adjacent_is_gnd else (gnd_layers[0] if gnd_layers else adjacent_layer)
    pwr_plane = pwr_layers[0] if pwr_layers else None

    if (variant.require_adjacent_gnd or variant.impedance_controlled) and not adjacent_is_gnd:
        msg = (
            f"Reference block '{block.id}' on side '{side}' expects a GND reference plane "
            f"on adjacent layer '{adjacent_layer}', but stackup assigns '{stack_roles.get(adjacent_layer)}'."
        )
        if variant.impedance_controlled:
            errors.append(msg)
        else:
            warnings.append(msg)

    role_to_board_layer: dict[str, str | None] = {
        "TOP_SIG": top_sig,
        "BOT_SIG": bot_sig,
        "ADJ_GND": adj_gnd,
        "REF_GND": adj_gnd,
        "PWR_PLANE": pwr_plane,
    }

    layer_map: dict[str, str] = {
        "TOP_SIG": top_sig,
        "BOT_SIG": bot_sig,
        "ADJ_GND": adj_gnd,
        "REF_GND": adj_gnd,
    }
    if pwr_plane is not None:
        layer_map["PWR_PLANE"] = pwr_plane

    for src_layer, role in variant.layer_roles.items():
        mapped = role_to_board_layer.get(role)
        if mapped is None:
            errors.append(
                f"Reference block '{block.id}' uses layer '{src_layer}' (role '{role}'), "
                f"which has no matching layer in a {board_layers}-layer board stackup."
            )
            continue
        layer_map[src_layer] = mapped

    return layer_map, warnings, errors


# ---------------------------------------------------------------------------
# Expansion of `netlist.json -> blocks`
# ---------------------------------------------------------------------------


@dataclass
class ResolvedMacroInstance:
    """Resolved reference block instance ready for Pipeline 1 & Pipeline 2."""

    instance: BlockInstanceSpec
    definition: BlockDefinition
    variant_name: str
    variant: BlockVariantSpec
    fragment: BlockPcbFragment
    ref_map: dict[str, str]  # local_ref -> expanded board ref
    net_map: dict[str, str]  # local_net -> expanded board net
    layer_map: dict[str, str]
    computed_values: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def proxy_ref(self) -> str:
        return f"{MACRO_PROXY_PREFIX}{self.instance.id}"


@dataclass
class ExpandedBlocksResult:
    """Result of expanding all `netlist.blocks` into a flat standard `Netlist`."""

    netlist: Netlist
    macros: list[ResolvedMacroInstance]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def expand_netlist_blocks(
    netlist: Netlist,
    constraints: BoardConstraints | None = None,
    workspace_dir: Path | None = None,
    block_db: dict[str, BlockDefinition] | None = None,
) -> ExpandedBlocksResult:
    """Expand declarative `netlist.blocks` into flat components, nets, and resolved hard macros."""
    if not netlist.blocks:
        return ExpandedBlocksResult(netlist=netlist, macros=[])

    db = block_db if block_db is not None else load_block_db(workspace_dir=workspace_dir)
    board_layers = constraints.board.layers if constraints is not None else (
        netlist.board_hints.layers if netlist.board_hints is not None else 2
    )
    board_stackup = constraints.board.stackup if constraints is not None else None

    components = dict(netlist.components)
    functional_blocks = dict(netlist.functional_blocks)
    nets_by_name: dict[str, list[NetConnection]] = {}
    net_class_by_name: dict[str, str | None] = {}
    for net in netlist.nets:
        nets_by_name.setdefault(net.name, []).extend(net.connections)
        if net.net_class and not net_class_by_name.get(net.name):
            net_class_by_name[net.name] = net.net_class

    resolved_macros: list[ResolvedMacroInstance] = []
    all_warnings: list[str] = []
    all_errors: list[str] = []

    for inst in netlist.blocks:
        defn = resolve_block(inst.block, block_db=db, workspace_dir=workspace_dir)
        if defn is None:
            all_errors.append(f"Unknown reference block '{inst.block}' for instance '{inst.id}'.")
            continue

        # Validate & merge params
        merged_params: dict[str, Any] = {}
        for pspec in defn.params:
            val = inst.params.get(pspec.name, pspec.default)
            if val is not None and pspec.type in ("float", "int"):
                fval = float(val)
                if pspec.min is not None and fval < pspec.min:
                    all_errors.append(
                        f"Block '{inst.id}' ({defn.id}): param '{pspec.name}'={fval} < min {pspec.min}."
                    )
                if pspec.max is not None and fval > pspec.max:
                    all_errors.append(
                        f"Block '{inst.id}' ({defn.id}): param '{pspec.name}'={fval} > max {pspec.max}."
                    )
            merged_params[pspec.name] = val
        for k, v in inst.params.items():
            if k not in merged_params:
                merged_params[k] = v

        # Validate required ports
        port_nets: dict[str, str] = {}
        for port_spec in defn.ports:
            if port_spec.name in inst.ports:
                port_nets[port_spec.name] = inst.ports[port_spec.name]
            elif port_spec.default_net:
                port_nets[port_spec.name] = port_spec.default_net
            elif port_spec.required:
                all_errors.append(
                    f"Block '{inst.id}' ({defn.id}) is missing required port '{port_spec.name}'."
                )

        # Run parametric calculator if registered
        computed_values: dict[str, str] = {}
        if defn.calculator and defn.calculator in _CALCULATORS:
            try:
                computed_values = _CALCULATORS[defn.calculator](merged_params)
            except ValueError as exc:
                all_errors.append(f"Block '{inst.id}' ({defn.id}): {exc}")
                continue

        # Select variant and resolve layers
        try:
            variant_name, variant = select_block_variant(defn, board_layers, inst.variant)
        except ValueError as exc:
            all_errors.append(str(exc))
            continue

        layer_map, l_warnings, l_errors = resolve_block_layers(
            defn,
            variant,
            board_layers=board_layers,
            board_stackup=board_stackup,
            side=inst.side,
        )
        all_warnings.extend(l_warnings)
        all_errors.extend(l_errors)
        if l_errors:
            continue

        if defn.block_dir is None:
            all_errors.append(f"Block '{defn.id}' has no source directory on disk.")
            continue
        pcb_path = defn.block_dir / variant.pcb_file
        if not pcb_path.is_file():
            all_errors.append(f"Block '{defn.id}' variant '{variant_name}' missing PCB file: {pcb_path}")
            continue
        fragment = parse_block_pcb_fragment(pcb_path)

        # Expand components
        ref_map: dict[str, str] = {}
        fb_key = f"block_{inst.id}"
        fb_members: list[str] = []
        for ctmpl in defn.components:
            exp_ref = f"{ctmpl.local_ref}_{inst.id}"
            if exp_ref in components:
                all_errors.append(
                    f"Expanded designator collision '{exp_ref}' from block '{inst.id}'."
                )
                continue
            ref_map[ctmpl.local_ref] = exp_ref
            fb_members.append(exp_ref)

            override = inst.component_overrides.get(ctmpl.local_ref, {})
            value = str(override.get("value", computed_values.get(ctmpl.local_ref, ctmpl.value)))
            components[exp_ref] = ComponentSpec(
                symbol=str(override.get("symbol", ctmpl.symbol)),
                footprint=str(override.get("footprint", ctmpl.footprint)),
                value=value,
                mpn=override.get("mpn", ctmpl.mpn),
                lcsc=override.get("lcsc", ctmpl.lcsc),
                jlcpcb_type=override.get("jlcpcb_type", ctmpl.jlcpcb_type),
                package=override.get("package", ctmpl.package),
                block=fb_key,
                role=str(override.get("role", ctmpl.role or defn.description)),
                description=override.get("description", ctmpl.description),
            )

        functional_blocks[fb_key] = FunctionalBlock(
            title=f"{defn.name} ({inst.id})",
            description=defn.description,
            components=fb_members,
        )

        # Expand nets
        net_map: dict[str, str] = {}
        for ntmpl in defn.nets:
            if ntmpl.port is not None:
                exp_net = port_nets.get(ntmpl.port, f"{inst.id}_{ntmpl.name}")
            else:
                exp_net = f"{inst.id}_{ntmpl.name}"
            net_map[ntmpl.name] = exp_net
            conns = [
                NetConnection(ref=ref_map[c.ref], pin=c.pin)
                for c in ntmpl.connections
                if c.ref in ref_map
            ]
            nets_by_name.setdefault(exp_net, []).extend(conns)
            if ntmpl.net_class and not net_class_by_name.get(exp_net):
                net_class_by_name[exp_net] = ntmpl.net_class

        resolved_macros.append(
            ResolvedMacroInstance(
                instance=inst,
                definition=defn,
                variant_name=variant_name,
                variant=variant,
                fragment=fragment,
                ref_map=ref_map,
                net_map=net_map,
                layer_map=layer_map,
                computed_values=computed_values,
                warnings=l_warnings,
            )
        )

    if all_errors:
        return ExpandedBlocksResult(
            netlist=netlist,
            macros=resolved_macros,
            warnings=all_warnings,
            errors=all_errors,
        )

    expanded_nets = [
        NetSpec(name=name, connections=conns, net_class=net_class_by_name.get(name))
        for name, conns in nets_by_name.items()
    ]
    expanded_netlist = netlist.model_copy(
        update={
            "components": components,
            "functional_blocks": functional_blocks,
            "nets": expanded_nets,
            "blocks": [],
        }
    )
    return ExpandedBlocksResult(
        netlist=expanded_netlist,
        macros=resolved_macros,
        warnings=all_warnings,
        errors=[],
    )


# ---------------------------------------------------------------------------
# Rigid geometry transforms, proxy super-components, and copper injection
# ---------------------------------------------------------------------------


def _transform_local_point(
    x: float,
    y: float,
    mx: float,
    my: float,
    mrot_deg: float,
    side: str,
) -> tuple[float, float]:
    """Transform a point from macro-local frame to board coordinates (supports Y-flip for `bottom`)."""
    ly = -y if side == "bottom" else y
    rx, ry = rotate_vector(x, ly, mrot_deg)
    return (round(mx + rx, 4), round(my + ry, 4))


def build_macro_proxy_snapshot(
    snapshot: BoardGeometrySnapshot,
    constraints: BoardConstraints,
    macros: list[ResolvedMacroInstance],
) -> tuple[BoardGeometrySnapshot, BoardConstraints]:
    """Collapse hard-macro members into rigid proxy super-components for `place_board()`."""
    if not macros:
        return snapshot, constraints

    member_to_macro: dict[str, ResolvedMacroInstance] = {}
    member_to_local_ref: dict[str, str] = {}
    for m in macros:
        for local_ref, exp_ref in m.ref_map.items():
            member_to_macro[exp_ref] = m
            member_to_local_ref[exp_ref] = local_ref

    new_components: dict[str, ComponentGeometry] = {
        ref: comp for ref, comp in snapshot.components.items() if ref not in member_to_macro
    }

    # Remap external nets to proxy pins; omit purely internal macro nets from HPWL
    new_nets: dict[str, list[tuple[str, str]]] = {}
    macro_external_pads: dict[str, list[PadGeometry]] = {m.proxy_ref: [] for m in macros}

    for net_name, endpoints in snapshot.nets.items():
        owners = {member_to_macro[ref].proxy_ref for ref, _ in endpoints if ref in member_to_macro}
        has_external = any(ref not in member_to_macro for ref, _ in endpoints)
        if len(owners) == 1 and not has_external:
            # Purely internal net of a single macro — already pre-routed!
            continue

        remapped: list[tuple[str, str]] = []
        for ref, pin in endpoints:
            if ref in member_to_macro:
                m = member_to_macro[ref]
                local_ref = member_to_local_ref[ref]
                fp_local = m.fragment.footprints.get(local_ref)
                proxy_pin = f"{local_ref}:{pin}"
                remapped.append((m.proxy_ref, proxy_pin))
                if fp_local is not None:
                    ly = -fp_local.y_mm if m.instance.side == "bottom" else fp_local.y_mm
                    macro_external_pads[m.proxy_ref].append(
                        PadGeometry(
                            number=proxy_pin,
                            net=net_name,
                            x_mm=fp_local.x_mm,
                            y_mm=ly,
                            dx_0_mm=fp_local.x_mm,
                            dy_0_mm=ly,
                        )
                    )
            else:
                remapped.append((ref, pin))
        if len(remapped) >= 2:
            new_nets[net_name] = remapped

    new_anchors = dict(constraints.anchors)
    new_side_overrides = dict(constraints.side_overrides)

    for m in macros:
        x0, y0, x1, y1 = m.fragment.bbox_mm
        if m.instance.side == "bottom":
            y0, y1 = -y1, -y0
        bw = max(1.0, x1 - x0)
        bh = max(1.0, y1 - y0)
        layer_id = 2 if m.instance.side == "bottom" else 1
        new_side_overrides[m.proxy_ref] = m.instance.side
        if m.instance.anchor is not None:
            new_anchors[m.proxy_ref] = AnchorPlacement(
                x_mm=m.instance.anchor.x_mm,
                y_mm=m.instance.anchor.y_mm,
                rot_deg=m.instance.anchor.rot_deg,
            )
            init_x, init_y, init_rot = (
                m.instance.anchor.x_mm,
                m.instance.anchor.y_mm,
                m.instance.anchor.rot_deg,
            )
        else:
            init_x = constraints.board.width_mm / 2.0
            init_y = constraints.board.height_mm / 2.0
            init_rot = 0.0

        new_components[m.proxy_ref] = ComponentGeometry(
            designator=m.proxy_ref,
            primitive_id=m.proxy_ref,
            footprint=f"Macro:{m.definition.id}",
            x_mm=init_x,
            y_mm=init_y,
            rotation=init_rot,
            layer=layer_id,
            locked=m.instance.anchor is not None,
            pads=macro_external_pads[m.proxy_ref],
            courtyard_w_mm=bw,
            courtyard_h_mm=bh,
            courtyard_bounds_mm=(x0, y0, x1, y1),
        )

    proxy_snapshot = BoardGeometrySnapshot(
        extracted_at=snapshot.extracted_at,
        components_count=len(new_components),
        pads_count=sum(len(c.pads) for c in new_components.values()),
        nets_count=len(new_nets),
        board_outline=copy.deepcopy(snapshot.board_outline),
        components=new_components,
        nets=new_nets,
        keepout_rects=list(snapshot.keepout_rects),
        routed_tracks=list(snapshot.routed_tracks),
        routed_vias=list(snapshot.routed_vias),
    )
    proxy_constraints = constraints.model_copy(
        update={
            "anchors": new_anchors,
            "side_overrides": new_side_overrides,
        }
    )
    return proxy_snapshot, proxy_constraints


def unpack_macro_placements(
    proxy_placements: dict[str, dict[str, Any]],
    macros: list[ResolvedMacroInstance],
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[float, float, float, str]]]:
    """Expand proxy macro poses back into individual component placements + macro pose table."""
    placements = {
        ref: dict(pose)
        for ref, pose in proxy_placements.items()
        if not ref.startswith(MACRO_PROXY_PREFIX)
    }
    macro_poses: dict[str, tuple[float, float, float, str]] = {}

    for m in macros:
        pose = proxy_placements.get(m.proxy_ref)
        if pose is None:
            continue
        mx = float(pose["x_mm"])
        my = float(pose["y_mm"])
        mrot = float(pose.get("rot_deg", 0.0)) % 360.0
        mside = str(pose.get("side", m.instance.side)).lower()
        macro_poses[m.instance.id] = (mx, my, mrot, mside)

        for local_ref, exp_ref in m.ref_map.items():
            fp = m.fragment.footprints.get(local_ref)
            if fp is None:
                placements[exp_ref] = {
                    "x_mm": round(mx, 3),
                    "y_mm": round(my, 3),
                    "rot_deg": round(mrot, 3),
                    "side": mside,
                }
                continue
            gx, gy = _transform_local_point(fp.x_mm, fp.y_mm, mx, my, mrot, mside)
            # Exact KiCad `fp.Flip(pos, False)` Y-mirror preserves every pad when angle is (-crot + mrot) % 360
            if mside == "bottom":
                grot = (-fp.rot_deg + mrot) % 360.0
                comp_side = "top" if fp.layer == "B.Cu" else "bottom"
            else:
                grot = (fp.rot_deg + mrot) % 360.0
                comp_side = "bottom" if fp.layer == "B.Cu" else "top"

            placements[exp_ref] = {
                "x_mm": round(gx, 3),
                "y_mm": round(gy, 3),
                "rot_deg": round(grot, 3),
                "side": comp_side,
            }

    return placements, macro_poses


@dataclass(frozen=True)
class MacroCopperBundle:
    """Transformed board-coordinate copper tracks, vias, zones, and keepouts to inject."""

    tracks: list[dict[str, Any]]
    vias: list[dict[str, Any]]
    zones: list[dict[str, Any]]
    keepouts: list[dict[str, Any]]


def transform_macro_copper(
    macros: list[ResolvedMacroInstance],
    macro_poses: dict[str, tuple[float, float, float, str]],
) -> MacroCopperBundle:
    """Transform all internal locked tracks, vias, zones, and keepouts into board coordinates."""
    tracks_out: list[dict[str, Any]] = []
    vias_out: list[dict[str, Any]] = []
    zones_out: list[dict[str, Any]] = []
    keepouts_out: list[dict[str, Any]] = []

    for m in macros:
        pose = macro_poses.get(m.instance.id)
        if pose is None:
            continue
        mx, my, mrot, mside = pose

        for trk in m.fragment.tracks:
            exp_net = m.net_map.get(trk.net_name, trk.net_name)
            mapped_layer = m.layer_map.get(trk.layer, trk.layer)
            x1, y1 = _transform_local_point(trk.x1_mm, trk.y1_mm, mx, my, mrot, mside)
            x2, y2 = _transform_local_point(trk.x2_mm, trk.y2_mm, mx, my, mrot, mside)
            tracks_out.append(
                {
                    "net_name": exp_net,
                    "layer": mapped_layer,
                    "x1_mm": x1,
                    "y1_mm": y1,
                    "x2_mm": x2,
                    "y2_mm": y2,
                    "width_mm": trk.width_mm,
                    "locked": True,
                }
            )

        for via in m.fragment.vias:
            exp_net = m.net_map.get(via.net_name, via.net_name)
            vx, vy = _transform_local_point(via.x_mm, via.y_mm, mx, my, mrot, mside)
            vias_out.append(
                {
                    "net_name": exp_net,
                    "x_mm": vx,
                    "y_mm": vy,
                    "diameter_mm": via.diameter_mm,
                    "drill_mm": via.drill_mm,
                    "locked": True,
                }
            )

        for zn in m.fragment.zones:
            exp_net = m.net_map.get(zn.net_name, zn.net_name)
            mapped_layer = m.layer_map.get(zn.layer, zn.layer)
            pts = [_transform_local_point(px, py, mx, my, mrot, mside) for px, py in zn.points_mm]
            zones_out.append(
                {
                    "net_name": exp_net,
                    "layer": mapped_layer,
                    "points_mm": [[p[0], p[1]] for p in pts],
                    "locked": True,
                }
            )

        for ko in m.fragment.keepouts:
            mapped_layer = m.layer_map.get(ko.layer, ko.layer)
            pts = [_transform_local_point(px, py, mx, my, mrot, mside) for px, py in ko.points_mm]
            keepouts_out.append(
                {
                    "layer": mapped_layer,
                    "points_mm": [[p[0], p[1]] for p in pts],
                    "no_tracks": ko.no_tracks,
                    "no_vias": ko.no_vias,
                    "no_pour": ko.no_pour,
                }
            )

        # Symbolic role-based keepouts declared in block.json (e.g. `REF_GND` under hot-loop)
        for ko_spec in m.definition.keepouts:
            ko_layer = m.layer_map.get(ko_spec.layer_role)
            if not ko_layer:
                continue
            corners = [
                (ko_spec.x_min_mm, ko_spec.y_min_mm),
                (ko_spec.x_max_mm, ko_spec.y_min_mm),
                (ko_spec.x_max_mm, ko_spec.y_max_mm),
                (ko_spec.x_min_mm, ko_spec.y_max_mm),
            ]
            pts = [_transform_local_point(px, py, mx, my, mrot, mside) for px, py in corners]
            keepouts_out.append(
                {
                    "layer": ko_layer,
                    "points_mm": [[p[0], p[1]] for p in pts],
                    "no_tracks": ko_spec.no_tracks,
                    "no_vias": ko_spec.no_vias,
                    "no_pour": ko_spec.no_pour,
                }
            )

    return MacroCopperBundle(
        tracks=tracks_out,
        vias=vias_out,
        zones=zones_out,
        keepouts=keepouts_out,
    )
