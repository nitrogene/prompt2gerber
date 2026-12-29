"""Unit tests for the interactive macro PCB layout web/SVG UI (`prompt2gerber pcb ui`)."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from prompt2gerber.pcb_ui import (
    launch_macro_ui,
    load_macro_layout_state,
    render_macro_ui_html,
    save_macro_layout_state,
)
from prompt2gerber.scaffolder import scaffold_project


def test_macro_ui_load_render_save_and_http_roundtrip(tmp_path: Path) -> None:
    """`pcb_ui` loads workspace state, renders SVG/HTML, and saves edits via HTTP."""
    ws, _ = scaffold_project(tmp_path / "MacroUI", agent="antigravity")
    constraints = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    constraints["anchors"] = {
        "J1": {"x_mm": 5.0, "y_mm": 15.0, "rot_deg": 270.0, "edge_flush": "left"}
    }
    (ws / "constraints.json").write_text(json.dumps(constraints), encoding="utf-8")

    netlist = {
        "project": "MacroUI",
        "components": {
            "J1": {
                "symbol": "Connector:USB_C_Receptacle_USB2.0_16P",
                "footprint": "Connector_USB:USB_C_Receptacle_Palconn_UTC16-G",
            },
            "SW1": {
                "symbol": "Switch:SW_Push",
                "footprint": "Button_Switch_SMD:SW_SPST_PTS645",
                "value": "RESET",
            },
        },
        "nets": [],
    }
    (ws / "netlist.json").write_text(json.dumps(netlist), encoding="utf-8")

    state = load_macro_layout_state(ws)
    assert state["anchors"]["J1"]["is_connector"] is True
    assert state["anchors"]["J1"]["width_mm"] == 9.0
    assert [c["ref"] for c in state["available_components"]] == ["SW1"]

    html = render_macro_ui_html(state)
    assert "<svg id=\"board-svg\"></svg>" in html
    assert "MacroUI" in html

    # Start HTTP server non-blocking on auto-selected port
    url, server = launch_macro_ui(ws, port=0, open_browser=False, block=False)
    token = server.session_token
    try:
        with urllib.request.urlopen(f"{url}api/state", timeout=5) as resp:
            fetched = json.loads(resp.read().decode("utf-8"))
        assert fetched["board"]["width_mm"] == 40.0

        # Save updated board width + anchor via POST /api/save
        payload = json.dumps(
            {
                "board": {
                    "width_mm": 80.0,
                    "height_mm": 50.0,
                    "mounting_holes": [{"x_mm": 4.0, "y_mm": 4.0, "drill_mm": 3.2, "pad_mm": 6.0}],
                },
                "anchors": {
                    "J1": {"x_mm": 76.0, "y_mm": 25.0, "rot_deg": 90.0, "edge_flush": "right"}
                },
            }
        ).encode("utf-8")

        # Missing session token must be rejected (403)
        req_unauth = urllib.request.Request(
            f"{url}api/save",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_unauth, timeout=5)
            raise AssertionError("Expected HTTP 403 for missing session token")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        # Cross-origin request must be rejected (403)
        req_csrf = urllib.request.Request(
            f"{url}api/save",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "X-P2G-Token": token,
                "Origin": "https://evil.example",
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(req_csrf, timeout=5)
            raise AssertionError("Expected HTTP 403 for cross-origin POST")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        # Authorized POST with session token succeeds
        req = urllib.request.Request(
            f"{url}api/save",
            data=payload,
            headers={"Content-Type": "application/json", "X-P2G-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        assert res["ok"] is True
    finally:
        server.shutdown()
        server.server_close()

    updated = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    assert updated["board"]["width_mm"] == 80.0
    assert updated["board"]["height_mm"] == 50.0
    assert len(updated["board"]["mounting_holes"]) == 1
    assert updated["anchors"]["J1"]["x_mm"] == 76.0
    assert updated["anchors"]["J1"]["rot_deg"] == 90.0

    # Also test direct save helper (including fixing SW1 then unfixing J1)
    save_macro_layout_state(
        ws,
        {
            "board": {"width_mm": 85.0},
            "anchors": {"SW1": {"x_mm": 10.0, "y_mm": 10.0, "rot_deg": 0.0}},
        },
    )
    saved_after_unfix = json.loads((ws / "constraints.json").read_text(encoding="utf-8"))
    assert saved_after_unfix["board"]["width_mm"] == 85.0
    assert list(saved_after_unfix["anchors"].keys()) == ["SW1"]


def test_pcb_ui_resolves_manifest_package_dimensions_and_hole_diameter(tmp_path: Path) -> None:
    """I2/M3 regression: manifest package `width_mm`/`length_mm` and `pad_mm` hole keepouts are honored."""
    from prompt2gerber.engines.placer.annealer import _collect_obstacle_rects
    from prompt2gerber.engines.placer.geometry import BoardGeometrySnapshot
    from prompt2gerber.pcb_ui import load_macro_layout_state, render_macro_ui_html
    from prompt2gerber.schemas import BoardConstraints

    ws = tmp_path / "PkgWs"
    ws.mkdir()
    (ws / "netlist.json").write_text(
        json.dumps(
            {
                "project": "Pkg<Test>",
                "components": {
                    "U1": {
                        "symbol": "MCU:RP2040",
                        "footprint": "Package_DFN_QFN:QFN-56",
                        "package": "QFN56",
                    }
                },
                "nets": [],
            }
        ),
        encoding="utf-8",
    )
    (ws / "constraints.json").write_text(
        json.dumps(
            {
                "project": "Pkg<Test>",
                "board": {
                    "width_mm": 50.0,
                    "height_mm": 40.0,
                    "layers": 2,
                    "mounting_holes": [{"x_mm": 4.0, "y_mm": 4.0, "drill_mm": 3.2, "pad_mm": 6.0}],
                },
                "anchors": {"U1": {"x_mm": 25.0, "y_mm": 20.0, "rot_deg": 0.0}},
            }
        ),
        encoding="utf-8",
    )
    (ws / "manifest.json").write_text(
        json.dumps(
            {
                "project": "Pkg<Test>",
                "packages": {"QFN56": {"width_mm": 7.5, "length_mm": 8.2}},
                "components": {"U1": {"package": "QFN56"}},
            }
        ),
        encoding="utf-8",
    )

    state = load_macro_layout_state(ws)
    assert state["anchors"]["U1"]["width_mm"] == 7.5
    assert state["anchors"]["U1"]["height_mm"] == 8.2

    html_doc = render_macro_ui_html(state)
    assert "Pkg&lt;Test&gt;" in html_doc
    assert "diameter_mm: pad" in html_doc

    c = BoardConstraints.model_validate(json.loads((ws / "constraints.json").read_text(encoding="utf-8")))
    snap = BoardGeometrySnapshot(
        extracted_at="2026-12-15T00:00:00Z",
        components_count=0,
        pads_count=0,
        nets_count=0,
        board_outline={"origin_x_mm": 0.0, "origin_y_mm": 0.0, "width_mm": 50.0, "height_mm": 40.0},
        components={},
        nets={},
    )
    rects = _collect_obstacle_rects(snap, c)
    # radius = 6.0 / 2 + 0.75 = 3.75 -> box [0.25, 0.25, 7.75, 7.75]
    assert rects == [(0.25, 0.25, 7.75, 7.75)]
