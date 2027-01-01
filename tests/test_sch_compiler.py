"""Unit tests for KiCad schematic compiler helpers (`sch_compiler.py`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Self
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
    assert erc.info_warnings_count == 1
    assert erc.warning_counts_by_type == {"lib_symbol_mismatch": 1}


def test_write_fallback_kicad_sym_appends_and_deduplicates(tmp_path: Path) -> None:
    """Appends new symbols to existing `.kicad_sym` and skips duplicates."""
    comp1 = ComponentDefinition(
        mpn="IC_ONE",
        manufacturer="Acme",
        role="ic",
        package="SOIC-8",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/ic1.pdf",
        pins=[ComponentPin(number="1", name="IN", type="input")],
    )
    comp2 = ComponentDefinition(
        mpn="IC_TWO",
        manufacturer="Acme",
        role="ic",
        package="SOIC-8",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/ic2.pdf",
        pins=[ComponentPin(number="1", name="OUT", type="output")],
    )
    sym_path = tmp_path / "custom.kicad_sym"
    _write_fallback_kicad_sym(sym_path, "IC_ONE", comp1)
    _write_fallback_kicad_sym(sym_path, "IC_ONE", comp1)  # duplicate no-op
    _write_fallback_kicad_sym(sym_path, "IC_TWO", comp2)  # append
    text = sym_path.read_text(encoding="utf-8")
    assert text.count('(symbol "IC_ONE"') == 1
    assert text.count('(symbol "IC_TWO"') == 1


def test_ensure_missing_symbols_from_db_all_resolution_paths(tmp_path: Path) -> None:
    """`_ensure_missing_symbols_from_db` handles local, stock, builtin, and DB fallback paths."""
    from prompt2gerber.kicad.sch_compiler import _ensure_missing_symbols_from_db
    from prompt2gerber.schemas import Netlist

    local_dir = tmp_path / "libs" / "symbols"
    stock_dir = tmp_path / "stock_syms"
    builtin_dir = tmp_path / "builtin_syms"
    for d in (local_dir, stock_dir, builtin_dir):
        d.mkdir(parents=True, exist_ok=True)

    (local_dir / "LocalLib.kicad_sym").write_text('(kicad_symbol_lib (symbol "LocalPart"))\n', encoding="utf-8")
    (stock_dir / "StockLib.kicad_sym").write_text('(kicad_symbol_lib (symbol "StockPart"))\n', encoding="utf-8")
    (builtin_dir / "BuiltinLib.kicad_sym").write_text('(kicad_symbol_lib (symbol "BuiltinPart"))\n', encoding="utf-8")
    (stock_dir / "PartialStock.kicad_sym").write_text('(kicad_symbol_lib (symbol "OtherPart"))\n', encoding="utf-8")

    db_comp_new = ComponentDefinition(
        mpn="SYNTH_NEW",
        manufacturer="Acme",
        role="ic",
        package="SOIC-8",
        symbol="CustomNew:SYNTH_NEW",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/new.pdf",
        pins=[ComponentPin(number="1", name="VCC", type="power_in")],
    )
    db_comp_partial = ComponentDefinition(
        mpn="SYNTH_PARTIAL",
        manufacturer="Acme",
        role="ic",
        package="SOIC-8",
        symbol="PartialStock:SYNTH_PARTIAL",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/partial.pdf",
        pins=[ComponentPin(number="1", name="GND", type="power_in")],
    )

    netlist = Netlist.model_validate(
        {
            "project": "SymTest",
            "components": {
                "U1": {"symbol": "LocalLib:LocalPart", "footprint": "F:1", "role": "ic", "block": "core"},
                "U2": {"symbol": "StockLib:StockPart", "footprint": "F:1", "role": "ic", "block": "core"},
                "U3": {"symbol": "BuiltinLib:BuiltinPart", "footprint": "F:1", "role": "ic", "block": "core"},
                "U4": {"symbol": "CustomNew:SYNTH_NEW", "mpn": "SYNTH_NEW", "footprint": "F:1", "role": "ic", "block": "core"},
                "U5": {"symbol": "PartialStock:SYNTH_PARTIAL", "mpn": "SYNTH_PARTIAL", "footprint": "F:1", "role": "ic", "block": "core"},
            },
            "nets": [{"name": "N1", "connections": [{"ref": "U1", "pin": "1"}, {"ref": "U2", "pin": "1"}]}],
        }
    )

    with (
        patch(
            "prompt2gerber.kicad.sch_compiler.load_component_db",
            return_value={"SYNTH_NEW": db_comp_new, "SYNTH_PARTIAL": db_comp_partial},
        ),
        patch("prompt2gerber.kicad.sch_compiler.get_builtin_symbols_dir", return_value=builtin_dir),
    ):
        overrides = _ensure_missing_symbols_from_db(netlist, local_dir, stock_dir, workspace_dir=tmp_path)

    assert "U1" not in overrides
    assert "U2" not in overrides
    assert overrides["U3"] == "BuiltinLib:BuiltinPart"
    assert (local_dir / "BuiltinLib.kicad_sym").is_file()
    assert overrides["U4"] == "CustomNew:SYNTH_NEW"
    assert (local_dir / "CustomNew.kicad_sym").is_file()
    assert overrides["U5"] == "_p2g_db_PartialStock:SYNTH_PARTIAL"
    assert (local_dir / "_p2g_db_PartialStock.kicad_sym").is_file()


def test_export_sch_svg_and_run_sch_erc_error_paths(tmp_path: Path) -> None:
    """`export_sch_svg` returns generated SVGs and `run_sch_erc` handles missing CLI / failure."""
    import pytest

    from prompt2gerber.kicad.sch_compiler import _configure_skidl_env, export_sch_svg

    _configure_skidl_env(tmp_path / "sym", tmp_path / "fp")

    sch = tmp_path / "board.kicad_sch"
    sch.write_text("(kicad_sch)", encoding="utf-8")
    out_dir = tmp_path / "out"

    with patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=None):
        with pytest.raises(RuntimeError, match="kicad-cli not found"):
            run_sch_erc(sch, tmp_path / "erc.json")
        assert export_sch_svg(sch, out_dir) is None

    def _fake_svg_run(cmd: list[str], **_kwargs: object) -> object:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "board.svg").write_text("<svg/>", encoding="utf-8")
        return type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    with (
        patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=Path("kicad-cli")),
        patch("prompt2gerber.kicad.sch_compiler.subprocess.run", side_effect=_fake_svg_run),
    ):
        svg_path = export_sch_svg(sch, out_dir)
    assert svg_path is not None and svg_path.name == "board.svg"

    # Non-zero exit without report file raises RuntimeError
    fail_proc = type("Proc", (), {"returncode": 2, "stdout": "", "stderr": "boom"})()
    with (
        patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=Path("kicad-cli")),
        patch("prompt2gerber.kicad.sch_compiler.subprocess.run", return_value=fail_proc),
        pytest.raises(RuntimeError, match="ERC report was not generated"),
    ):
        run_sch_erc(sch, tmp_path / "missing_erc.json")


def test_compile_netlist_to_schematic_with_mocked_skidl(tmp_path: Path) -> None:
    """`compile_netlist_to_schematic` wires SKiDL parts/nets, PWR_FLAG, NC pins, and ERC cleanly."""
    import builtins
    import sys
    import types

    import pytest

    from prompt2gerber.kicad.discovery import KiCadLibraries
    from prompt2gerber.kicad.sch_compiler import ErcReport, compile_netlist_to_schematic
    from prompt2gerber.schemas import Netlist

    netlist = Netlist.model_validate(
        {
            "project": "MockSch",
            "power_rails": {"VCC_3V3": {"nominal_v": 3.3, "type": "regulated"}},
            "components": {
                "R1": {
                    "symbol": "Device:R",
                    "footprint": "Resistor_SMD:R_0603_1608Metric",
                    "value": "10k",
                    "role": "resistor",
                    "block": "core",
                }
            },
            "nets": [
                {"name": "VCC_3V3", "connections": [{"ref": "R1", "pin": "1"}]},
                {"name": "GND_ISO", "connections": [{"ref": "R1", "pin": "2"}]},
            ],
        }
    )

    with (
        patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=None),
        pytest.raises(RuntimeError, match="kicad-cli not found"),
    ):
        compile_netlist_to_schematic(netlist, tmp_path)

    sym_dir = tmp_path / "kicad_sym"
    fp_dir = tmp_path / "kicad_fp"
    sym_dir.mkdir()
    fp_dir.mkdir()
    fake_libs = KiCadLibraries(
        symbols_dir=sym_dir,
        footprints_dir=fp_dir,
        symbol_count=10,
        footprint_lib_count=10,
    )

    created_flags: list[object] = []
    removed_flags: list[object] = []
    nc_attached: list[str] = []

    class _FakePin:
        def __init__(self, num: str, func: str = "PASSIVE") -> None:
            self.num = num
            self.func = func
            self._connected = False

        def is_connected(self) -> bool:
            return self._connected

        def __iadd__(self, other: object) -> Self:
            self._connected = True
            if other == "NC_SENTINEL":
                nc_attached.append(self.num)
            return self

    class _FakeCircuit:
        def rmv_parts(self, part: object) -> None:
            removed_flags.append(part)

    class _FakePart:
        def __init__(self, lib: str, sym: str, **_kwargs: object) -> None:
            self.lib = lib
            self.sym = sym
            self.ref = ""
            self.circuit = _FakeCircuit()
            self.pins = [_FakePin("1", "PASSIVE"), _FakePin("2", "PASSIVE"), _FakePin("3", "OUTPUT")]
            if sym == "PWR_FLAG":
                created_flags.append(self)

        def __getitem__(self, key: object) -> _FakePin:
            idx = int(str(key)) - 1
            return self.pins[idx]

    class _FakeNet:
        def __init__(self, name: str) -> None:
            self.name = name
            self.pins: list[_FakePin] = []

        def __iadd__(self, pin: _FakePin) -> Self:
            pin._connected = True
            self.pins.append(pin)
            return self

    fake_skidl = types.ModuleType("skidl")
    fake_skidl.KICAD9 = "kicad9"  # type: ignore[attr-defined]
    fake_skidl.lib_search_paths = {"kicad9": []}  # type: ignore[attr-defined]
    fake_skidl.reset = lambda: None  # type: ignore[attr-defined]
    fake_skidl.set_default_tool = lambda _t: None  # type: ignore[attr-defined]
    fake_skidl.Part = _FakePart  # type: ignore[attr-defined]
    fake_skidl.Net = _FakeNet  # type: ignore[attr-defined]
    fake_skidl.ERC = lambda: None  # type: ignore[attr-defined]
    fake_skidl.generate_netlist = lambda file_, **_kw: Path(file_).write_text("(export)", encoding="utf-8")  # type: ignore[attr-defined]

    ok_erc = ErcReport(ok=True, errors_count=0, warnings_count=0)
    prev_nc = getattr(builtins, "NC", None)
    builtins.NC = "NC_SENTINEL"  # type: ignore[attr-defined]
    try:
        with (
            patch.dict(sys.modules, {"skidl": fake_skidl}),
            patch("prompt2gerber.kicad.sch_compiler.find_kicad_cli", return_value=Path("kicad-cli")),
            patch("prompt2gerber.kicad.sch_compiler.find_kicad_libraries", return_value=fake_libs),
            patch("prompt2gerber.kicad.sch_compiler._ensure_missing_symbols_from_db", return_value={"R1": "Device:R"}),
            patch("prompt2gerber.kicad.sch_compiler.write_hierarchical_schematic") as mock_write_sch,
            patch("prompt2gerber.kicad.sch_compiler.run_sch_erc", return_value=ok_erc),
            patch("prompt2gerber.kicad.sch_compiler.export_sch_svg", return_value=[]),
        ):
            net_file, sch_file, erc = compile_netlist_to_schematic(netlist, tmp_path)
    finally:
        if prev_nc is None:
            delattr(builtins, "NC")
        else:
            builtins.NC = prev_nc  # type: ignore[attr-defined]

    assert erc.ok is True
    assert net_file.is_file()
    assert sch_file == tmp_path / "MockSch.kicad_sch"
    assert len(created_flags) == 2  # VCC_3V3 and isolated GND_ISO
    assert len(removed_flags) == 2  # PWR_FLAGs removed before netlist export
    assert nc_attached == ["3"]  # unused OUTPUT pin marked NC
    mock_write_sch.assert_called_once()

