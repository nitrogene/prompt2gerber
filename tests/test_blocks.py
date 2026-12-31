"""Tests for KiCad 10-compatible reference circuit blocks (hard macros)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.engines.blocks import (
    build_macro_proxy_snapshot,
    expand_netlist_blocks,
    parse_block_pcb_fragment,
    resolve_block_layers,
    resolve_board_stackup_roles,
    select_block_variant,
    transform_macro_copper,
    unpack_macro_placements,
)
from prompt2gerber.engines.placer import place_board
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
)
from prompt2gerber.kicad.anchor_check import check_constraints_preflight
from prompt2gerber.llm.client import build_netlist_context
from prompt2gerber.mcp_server import handle_mcp_request
from prompt2gerber.migration_audit import audit_workspace_migration
from prompt2gerber.schemas import BoardConstraints, BoardSpec, Netlist
from prompt2gerber.schemas.block_db import (
    BlockDefinition,
    BlockVariantSpec,
    load_block_db,
    resolve_block,
    search_block_catalog,
)


def _sample_netlist_with_buck(
    *,
    vout_v: float = 5.0,
    side: str = "top",
    variant: str | None = None,
    en_port: str | None = None,
    anchor: dict[str, float] | None = None,
) -> Netlist:
    ports = {"VIN": "VIN_12V", "VOUT": "VOUT_5V", "GND": "GND"}
    if en_port is not None:
        ports["EN"] = en_port
    block_entry: dict[str, object] = {
        "id": "BUCK1",
        "block": "power/tps54331_buck",
        "params": {"vin_v": 12.0, "vout_v": vout_v, "iout_a": 2.0},
        "ports": ports,
        "side": side,
    }
    if variant is not None:
        block_entry["variant"] = variant
    if anchor is not None:
        block_entry["anchor"] = anchor
    return Netlist.model_validate(
        {
            "project": "BuckMacroDemo",
            "blocks": [block_entry],
            "components": {
                "J1": {
                    "symbol": "Connector:Conn_01x02_Pin",
                    "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
                    "value": "VIN_IN",
                    "block": "io",
                    "role": "Input power header",
                },
                "R_LED": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "1k",
                    "block": "io",
                    "role": "Power LED resistor",
                },
                "D_LED": {
                    "symbol": "Device:LED",
                    "footprint": "LED_SMD:LED_0603_1608Metric",
                    "value": "GREEN",
                    "block": "io",
                    "role": "Power indicator LED",
                },
            },
            "functional_blocks": {
                "io": {
                    "title": "I/O & Indicator",
                    "description": "Input header and power LED",
                    "components": ["J1", "R_LED", "D_LED"],
                }
            },
            "nets": [
                {"name": "VIN_12V", "connections": [{"ref": "J1", "pin": "1"}]},
                {
                    "name": "GND",
                    "connections": [
                        {"ref": "J1", "pin": "2"},
                        {"ref": "D_LED", "pin": "1"},
                    ],
                },
                {"name": "VOUT_5V", "connections": [{"ref": "R_LED", "pin": "1"}]},
                {
                    "name": "LED_A",
                    "connections": [
                        {"ref": "R_LED", "pin": "2"},
                        {"ref": "D_LED", "pin": "2"},
                    ],
                },
            ],
        }
    )


def test_builtin_block_catalog_and_fragments() -> None:
    db = load_block_db()
    assert "power/tps54331_buck" in db
    buck = resolve_block("tps54331_buck", block_db=db)
    assert buck is not None
    assert buck.id == "power/tps54331_buck"
    assert buck.min_layers == 2
    assert set(buck.variants.keys()) == {"default", "4l"}
    assert buck.block_dir is not None

    frag_2l = parse_block_pcb_fragment(buck.block_dir / "default.kicad_pcb")
    assert "U1" in frag_2l.footprints
    assert "L1" in frag_2l.footprints
    assert len(frag_2l.tracks) >= 10
    assert len(frag_2l.vias) >= 8

    frag_4l = parse_block_pcb_fragment(buck.block_dir / "4l.kicad_pcb")
    assert len(frag_4l.zones) >= 1
    assert frag_4l.zones[0].layer == "In2.Cu"

    hits = search_block_catalog("buck tps54331")
    assert len(hits) == 1
    assert hits[0]["id"] == "power/tps54331_buck"


def test_workspace_libs_blocks_override(tmp_path: Path) -> None:
    custom_dir = tmp_path / "libs" / "blocks" / "custom.kicad_blocks" / "mini_ldo.kicad_block"
    custom_dir.mkdir(parents=True)
    (custom_dir / "block.json").write_text(
        json.dumps(
            {
                "id": "custom/mini_ldo",
                "family": "custom",
                "name": "mini_ldo",
                "description": "Custom local LDO block",
                "keywords": ["ldo", "custom"],
                "ports": [{"name": "VIN"}, {"name": "VOUT"}, {"name": "GND"}],
                "variants": {"default": {"pcb_file": "default.kicad_pcb", "min_layers": 2}},
            }
        ),
        encoding="utf-8",
    )
    (custom_dir / "default.kicad_pcb").write_text(
        '(kicad_pcb (version 20240108) (net 0 "") (net 1 "VIN"))\n',
        encoding="utf-8",
    )
    db = load_block_db(workspace_dir=tmp_path)
    assert "custom/mini_ldo" in db
    assert "power/tps54331_buck" in db


def test_variant_selection_and_layer_role_remapping() -> None:
    buck = resolve_block("power/tps54331_buck")
    assert buck is not None

    # 2L selects default; 4L and 6L select 4l
    v2_name, v2 = select_block_variant(buck, board_layers=2)
    assert v2_name == "default"
    v4_name, v4 = select_block_variant(buck, board_layers=4)
    assert v4_name == "4l"
    v6_name, v6 = select_block_variant(buck, board_layers=6)
    assert v6_name == "4l"

    # 6L remaps In2.Cu (PWR_PLANE) -> In4.Cu and REF_GND -> In1.Cu
    lmap_6l, warns_6l, errs_6l = resolve_block_layers(buck, v6, board_layers=6, side="top")
    assert not errs_6l
    assert not warns_6l
    assert lmap_6l["F.Cu"] == "F.Cu"
    assert lmap_6l["In1.Cu"] == "In1.Cu"
    assert lmap_6l["In2.Cu"] == "In4.Cu"
    assert lmap_6l["REF_GND"] == "In1.Cu"

    # 2L maps REF_GND -> B.Cu
    lmap_2l, warns_2l, errs_2l = resolve_block_layers(buck, v2, board_layers=2, side="top")
    assert not errs_2l
    assert not warns_2l
    assert lmap_2l["REF_GND"] == "B.Cu"

    # Bottom-side flip on 2L mirrors F.Cu -> B.Cu and REF_GND -> F.Cu (with warning since F.Cu is SIG)
    lmap_bot, warns_bot, errs_bot = resolve_block_layers(buck, v2, board_layers=2, side="bottom")
    assert not errs_bot
    assert lmap_bot["F.Cu"] == "B.Cu"
    assert lmap_bot["B.Cu"] == "F.Cu"
    assert warns_bot  # adjacent layer F.Cu is SIG, not GND

    # Custom reversed 4L stackup triggers warning on non-impedance block, error on impedance block
    custom_stack = {"In1.Cu": "PWR", "In2.Cu": "GND"}
    assert resolve_board_stackup_roles(4, custom_stack)["In1.Cu"] == "PWR"
    _, warns_rev, errs_rev = resolve_block_layers(
        buck, v4, board_layers=4, board_stackup=custom_stack, side="top"
    )
    assert not errs_rev
    assert warns_rev

    rf_block = BlockDefinition(
        id="rf/test_50ohm",
        family="rf",
        name="test_50ohm",
        description="RF test",
        variants={
            "4l": BlockVariantSpec(
                pcb_file="4l.kicad_pcb",
                min_layers=4,
                require_adjacent_gnd=True,
                impedance_controlled=True,
            )
        },
    )
    _, _, errs_rf = resolve_block_layers(
        rf_block, rf_block.variants["4l"], board_layers=4, board_stackup=custom_stack, side="top"
    )
    assert errs_rf


def test_expand_netlist_blocks_parametric_and_ports() -> None:
    nl = _sample_netlist_with_buck(vout_v=3.3)
    constraints_4l = BoardConstraints(
        project="BuckMacroDemo",
        board=BoardSpec(width_mm=60.0, height_mm=40.0, layers=4),
    )

    res = expand_netlist_blocks(nl, constraints=constraints_4l)
    assert not res.errors
    assert len(res.macros) == 1
    m = res.macros[0]
    assert m.variant_name == "4l"

    # Expanded components present with prefix and deterministic 3.3V feedback resistor (30.9k E96)
    assert "U1_BUCK1" in res.netlist.components
    assert "R_FB1_BUCK1" in res.netlist.components
    assert res.netlist.components["R_FB1_BUCK1"].value == "30.9k"
    assert res.netlist.components["R_FB2_BUCK1"].value == "10k"

    # Optional EN port omitted -> internal net BUCK1_EN connects U1_BUCK1:3 and R_EN_BUCK1:2
    net_map = {n.name: {(c.ref, c.pin) for c in n.connections} for n in res.netlist.nets}
    assert ("U1_BUCK1", "3") in net_map["BUCK1_EN"]
    assert ("R_EN_BUCK1", "2") in net_map["BUCK1_EN"]
    # External port VIN merged with J1:1
    assert ("J1", "1") in net_map["VIN_12V"]
    assert ("U1_BUCK1", "2") in net_map["VIN_12V"]

    # Out-of-range voltage produces deterministic error
    bad_nl = _sample_netlist_with_buck(vout_v=15.0)  # vout > vin=12V
    bad_res = expand_netlist_blocks(bad_nl, constraints=constraints_4l)
    assert bad_res.errors


def test_rigid_proxy_placement_and_bottom_flip_copper_transform() -> None:
    nl = _sample_netlist_with_buck(
        vout_v=5.0,
        side="bottom",
        anchor={"x_mm": 30.0, "y_mm": 20.0, "rot_deg": 90.0},
    )
    constraints_6l = BoardConstraints(
        project="BuckMacroDemo",
        board=BoardSpec(width_mm=80.0, height_mm=60.0, layers=6),
    )
    expanded = expand_netlist_blocks(nl, constraints=constraints_6l)
    assert not expanded.errors
    macro = expanded.macros[0]

    # Build a synthetic BoardGeometrySnapshot matching expanded components
    comps: dict[str, ComponentGeometry] = {}
    for ref, cspec in expanded.netlist.components.items():
        comps[ref] = ComponentGeometry(
            designator=ref,
            primitive_id=ref,
            footprint=cspec.footprint,
            x_mm=10.0,
            y_mm=10.0,
            rotation=0.0,
            layer=1,
            locked=False,
            pads=[PadGeometry(number="1", net="", x_mm=10.0, y_mm=10.0, dx_0_mm=0.0, dy_0_mm=0.0)],
            courtyard_w_mm=2.0,
            courtyard_h_mm=2.0,
        )
    nets_dict = {n.name: [(c.ref, c.pin) for c in n.connections] for n in expanded.netlist.nets}
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-31T00:00:00Z",
        components_count=len(comps),
        pads_count=len(comps),
        nets_count=len(nets_dict),
        board_outline={"width_mm": 80.0, "height_mm": 60.0},
        components=comps,
        nets=nets_dict,
    )

    proxy_snap, proxy_constraints = build_macro_proxy_snapshot(snap, constraints_6l, expanded.macros)
    assert macro.proxy_ref in proxy_snap.components
    assert "U1_BUCK1" not in proxy_snap.components
    assert macro.proxy_ref in proxy_constraints.anchors

    placement = place_board(
        snapshot=proxy_snap,
        constraints=proxy_constraints,
        iterations=150,
        seed=42,
    )
    unpacked, macro_poses = unpack_macro_placements(placement.placements, expanded.macros)
    assert "U1_BUCK1" in unpacked
    assert "L1_BUCK1" in unpacked
    assert unpacked["U1_BUCK1"]["side"] == "bottom"

    # Relative Euclidean distance between U1 and L1 must be strictly preserved under flip + 90 deg rotation
    fp_u1 = macro.fragment.footprints["U1"]
    fp_l1 = macro.fragment.footprints["L1"]
    orig_dist = math.hypot(fp_l1.x_mm - fp_u1.x_mm, fp_l1.y_mm - fp_u1.y_mm)
    new_dist = math.hypot(
        unpacked["L1_BUCK1"]["x_mm"] - unpacked["U1_BUCK1"]["x_mm"],
        unpacked["L1_BUCK1"]["y_mm"] - unpacked["U1_BUCK1"]["y_mm"],
    )
    assert math.isclose(orig_dist, new_dist, abs_tol=1e-2)

    copper = transform_macro_copper(expanded.macros, macro_poses)
    assert len(copper.tracks) == len(macro.fragment.tracks)
    assert all(t["layer"] == "B.Cu" for t in copper.tracks)  # flipped from F.Cu to B.Cu
    assert all(t["locked"] is True for t in copper.tracks)
    assert len(copper.vias) == len(macro.fragment.vias)
    # 4l variant zone on In2.Cu (PWR_PLANE) remapped to In4.Cu on 6L board
    assert len(copper.zones) == 1
    assert copper.zones[0]["layer"] == "In4.Cu"
    assert copper.zones[0]["net_name"] == "VOUT_5V"
    # Keepout on REF_GND resolved
    assert len(copper.keepouts) == 1


def test_cli_mcp_llm_preflight_and_audit_integration(tmp_path: Path) -> None:
    runner = CliRunner()
    res_list = runner.invoke(app, ["blocks", "list", "--json"])
    assert res_list.exit_code == 0
    listed = json.loads(res_list.stdout)
    assert any(item["id"] == "power/tps54331_buck" for item in listed)

    res_show = runner.invoke(app, ["blocks", "show", "power/tps54331_buck", "--json"])
    assert res_show.exit_code == 0
    shown = json.loads(res_show.stdout)
    assert shown["id"] == "power/tps54331_buck"
    assert "example_netlist_entry" in shown

    # MCP tools
    mcp_search = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "blocks_search", "arguments": {"query": "buck"}},
        }
    )
    assert mcp_search is not None
    payload_s = json.loads(mcp_search["result"]["content"][0]["text"])
    assert payload_s["results"][0]["id"] == "power/tps54331_buck"

    mcp_show = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "blocks_show", "arguments": {"block_id": "tps54331_buck"}},
        }
    )
    assert mcp_show is not None
    payload_show = json.loads(mcp_show["result"]["content"][0]["text"])
    assert payload_show["calculator"] == "tps54331_buck"

    # LLM context includes reference blocks
    ctx = build_netlist_context()
    assert "power/tps54331_buck" in ctx

    # Preflight catches 4l variant requested on 2L board
    (tmp_path / "constraints.json").write_text(
        json.dumps(
            {"project": "BuckMacroDemo", "board": {"width_mm": 60, "height_mm": 40, "layers": 2}}
        ),
        encoding="utf-8",
    )
    bad_nl = _sample_netlist_with_buck(variant="4l")
    issues = check_constraints_preflight(tmp_path, bad_nl)
    assert any(i.severity == "error" and "min_layers >= 4" in i.message for i in issues)

    # Migration audit suggests reference block when TPS54331DR is hand-wired
    (tmp_path / "netlist.json").write_text(
        json.dumps(
            {
                "project": "HandWiredBuck",
                "components": {
                    "U1": {
                        "symbol": "Regulator_Switching:TPS54331D",
                        "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                        "mpn": "TPS54331DR",
                        "block": "pwr",
                        "role": "buck",
                    }
                },
                "nets": [{"name": "GND", "connections": [{"ref": "U1", "pin": "7"}]}],
            }
        ),
        encoding="utf-8",
    )
    audit = audit_workspace_migration(tmp_path)
    assert any(item.code == "reference_block_available" for item in audit)
