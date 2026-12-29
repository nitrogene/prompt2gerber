"""Unit tests for KiCad schematic compiler helpers (`sch_compiler.py`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from prompt2gerber.kicad.sch_compiler import (
    _ensure_project_lib_tables,
    _map_pin_etype,
    _write_fallback_kicad_sym,
    run_sch_erc,
)
from prompt2gerber.schemas.component_db import ComponentDefinition, ComponentPin


def test_map_pin_etype_covers_common_types() -> None:
    assert _map_pin_etype("power_in") == "power_in"
    assert _map_pin_etype("power_out") == "power_out"
    assert _map_pin_etype("input") == "input"
    assert _map_pin_etype("output") == "output"
    assert _map_pin_etype("bidirectional") == "bidirectional"
    assert _map_pin_etype("open_collector") == "open_collector"
    assert _map_pin_etype("unknown_custom") == "passive"


def test_write_fallback_kicad_sym_and_lib_tables(tmp_path: Path) -> None:
    comp = ComponentDefinition(
        mpn="TESTIC1",
        manufacturer="Acme",
        role="ic",
        package="SOIC-8",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/ds.pdf",
        pins=[
            ComponentPin(number="1", name="VCC", type="power_in"),
            ComponentPin(number="2", name="GND", type="power_in"),
            ComponentPin(number="3", name="IO", type="bidirectional"),
        ],
    )
    sym_path = tmp_path / "libs" / "symbols" / "custom.kicad_sym"
    _write_fallback_kicad_sym(sym_path, "TESTIC1", comp)
    text = sym_path.read_text(encoding="utf-8")
    assert '(symbol "TESTIC1"' in text
    assert '(name "VCC"' in text
    assert '(number "3"' in text

    fp_dir = tmp_path / "libs" / "footprints" / "Local.pretty"
    fp_dir.mkdir(parents=True, exist_ok=True)
    _ensure_project_lib_tables(tmp_path)
    assert (tmp_path / "sym-lib-table").is_file()
    assert (tmp_path / "fp-lib-table").is_file()
    assert "custom" in (tmp_path / "sym-lib-table").read_text(encoding="utf-8")
    assert "Local" in (tmp_path / "fp-lib-table").read_text(encoding="utf-8")


def test_run_sch_erc_parses_violations_json(tmp_path: Path) -> None:
    sch = tmp_path / "demo.kicad_sch"
    sch.write_text("(kicad_sch)", encoding="utf-8")
    report = tmp_path / "erc.json"

    def _fake_run(cmd: list[str], **_kwargs: object) -> object:
        report.write_text(
            json.dumps(
                {
                    "sheets": [
                        {
                            "path": "/",
                            "violations": [
                                {"severity": "error", "type": "power_pin_not_driven", "description": "Err"},
                                {"severity": "warning", "type": "lib_symbol_mismatch", "description": "Warn"},
                            ],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    with (
        patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=Path("kicad-cli")),
        patch("prompt2gerber.kicad.sch_compiler.subprocess.run", side_effect=_fake_run),
    ):
        erc = run_sch_erc(sch, report)

    assert not erc.ok
    assert erc.errors_count == 1
    assert erc.warnings_count == 1
