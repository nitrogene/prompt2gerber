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
        req = urllib.request.Request(
            f"{url}api/save",
            data=payload,
            headers={"Content-Type": "application/json"},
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
