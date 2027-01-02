"""Unit tests for the lazy KiCad indexer and `data/components/` database."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.kicad.indexer import (
    SymbolPin,
    build_kicad_index,
    extract_symbol_pins_from_file,
    get_symbol_pins,
    search_kicad_index,
)
from prompt2gerber.schemas import ComponentDefinition, load_component_db
from prompt2gerber.schemas.component_db import (
    download_datasheets_parallel,
    ensure_datasheet,
    sync_components_from_github,
)

runner = CliRunner()


def test_build_and_search_kicad_index(tmp_path: Path) -> None:
    """Build index from synthetic `.kicad_sym` / `.pretty` files and search tokens."""
    sym_dir = tmp_path / "symbols"
    fp_dir = tmp_path / "footprints"
    sym_dir.mkdir()
    (fp_dir / "Resistor_SMD.pretty").mkdir(parents=True)

    (sym_dir / "Device.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "R" (pin_names (offset 0))\n'
        '    (symbol "R_0_1" (polyline))\n'
        '  )\n'
        '  (symbol "LED" (pin_names))\n'
        ')\n',
        encoding="utf-8",
    )
    (fp_dir / "Resistor_SMD.pretty" / "R_0603_1608Metric.kicad_mod").write_text("", encoding="utf-8")

    cache_file = tmp_path / "kicad_index.json"
    index = build_kicad_index(
        symbols_dir=sym_dir,
        footprints_dir=fp_dir,
        kicad_version="10.0.8",
        cache_path=cache_file,
    )

    assert cache_file.is_file()
    assert index.symbols == ["Device:R", "Device:LED"]
    assert index.footprints == ["Resistor_SMD:R_0603_1608Metric"]

    res = search_kicad_index(index, "0603", kind="footprints")
    assert res == {"footprints": ["Resistor_SMD:R_0603_1608Metric"]}


def test_load_repo_component_db() -> None:
    """All JSON files seeded in `data/components/` validate cleanly."""
    catalog = load_component_db()
    assert "ESP32-S3-WROOM-1-N16R2" in catalog
    assert "TPS54331DR" in catalog
    assert "TJA1051T/3/1J" in catalog
    assert "E-L9637D013TR" in catalog
    assert all(comp.datasheet_url.startswith("https://") for comp in catalog.values())
    assert all(
        comp.verification_tier in ("ai_extracted", "cross_verified", "human_verified", "hardware_verified")
        for comp in catalog.values()
    )
    assert any(comp.verification_tier == "human_verified" for comp in catalog.values())


def test_sync_components_from_github_mocked(tmp_path: Path) -> None:
    """`sync_components_from_github` downloads and validates component JSONs."""
    listing = json.dumps(
        [{"name": "demo.json", "download_url": "https://example.com/demo.json"}]
    ).encode("utf-8")
    comp_json = json.dumps(
        {
            "mpn": "DEMO-IC-1",
            "manufacturer": "DemoSemi",
            "role": "Test IC",
            "package": "SOIC-8",
            "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
            "datasheet_url": "https://example.com/demo.pdf",
            "verification_tier": "human_verified",
        }
    ).encode("utf-8")

    class _FakeResp(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    with patch(
        "prompt2gerber.schemas.component_db.urllib.request.urlopen",
        side_effect=[_FakeResp(listing), _FakeResp(comp_json)],
    ):
        synced, dest = sync_components_from_github(target_dir=tmp_path)

    assert synced == ["DEMO-IC-1"]
    assert (dest / "demo.json").is_file()


def test_cli_components_list_and_validate(tmp_path: Path) -> None:
    """`components list` and `components validate` run cleanly via CLI."""
    res_list = runner.invoke(app, ["components", "list"])
    assert res_list.exit_code == 0
    assert "ESP32-S3-WROOM-1-N16R2" in res_list.stdout

    sample = Path("data/components/power/tps54331dr.json")
    res_val = runner.invoke(app, ["components", "validate", str(sample)])
    assert res_val.exit_code == 0

    res_search = runner.invoke(app, ["search", "ESP32-C3", "--kind", "db"])
    assert res_search.exit_code == 0
    assert "ESP32-C3" in res_search.stdout
    assert "To Do" in res_search.stdout
    assert "[OK] TPS54331DR" in res_val.stdout


def test_ensure_datasheet_lazy_and_parallel(tmp_path: Path) -> None:
    """`ensure_datasheet` delegates to `fetch_datasheet_secure`, downloads once, and caches."""
    comp = ComponentDefinition(
        mpn="TJA1051T/3/1J",
        manufacturer="NXP",
        role="CAN",
        package="SOIC-8",
        footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
        datasheet_url="https://example.com/tja1051.pdf",
    )

    class _FakePdfResp(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    with (
        patch(
            "prompt2gerber.component_lookup._resolve_and_validate_datasheet_url",
            return_value=("https://example.com/tja1051.pdf", "example.com", 443, "93.184.216.34"),
        ),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            return_value=_FakePdfResp(b"%PDF-1.4 demo"),
        ) as mock_open,
    ):
        first = ensure_datasheet(comp, datasheets_dir=tmp_path)
        second = ensure_datasheet(comp, datasheets_dir=tmp_path)

        downloaded, errors = download_datasheets_parallel([comp], datasheets_dir=tmp_path)

    assert first == second
    assert first.read_bytes() == b"%PDF-1.4 demo"
    assert mock_open.call_count == 1
    assert errors == {}
    assert downloaded["TJA1051T/3/1J"] == first


def test_extract_and_cache_symbol_pins(tmp_path: Path) -> None:
    """`get_symbol_pins` extracts pins (including `extends`) and serves subsequent calls from cache."""
    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    sym_file = sym_dir / "Demo.kicad_sym"
    sym_file.write_text(
        '(kicad_symbol_lib\n'
        '  (symbol "BaseIC"\n'
        '    (symbol "BaseIC_1_1"\n'
        '      (pin power_in line (at 0 0 0) (length 2.54)\n'
        '        (name "VCC" (effects (font (size 1.27 1.27))))\n'
        '        (number "2" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin bidirectional line (at 0 2.54 0) (length 2.54)\n'
        '        (name "IO1" (effects (font (size 1.27 1.27))))\n'
        '        (number "1" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '      (pin passive line (at 0 5.08 0) (length 2.54)\n'
        '        (name "NC" (effects (font (size 1.27 1.27))))\n'
        '        (number "10" (effects (font (size 1.27 1.27))))\n'
        '      )\n'
        '    )\n'
        '  )\n'
        '  (symbol "ChildIC" (extends "BaseIC")\n'
        '    (property "Value" "ChildIC")\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )

    direct = extract_symbol_pins_from_file(sym_file, "ChildIC")
    assert direct == [
        SymbolPin(number="1", name="IO1", pin_type="bidirectional"),
        SymbolPin(number="2", name="VCC", pin_type="power_in"),
        SymbolPin(number="10", name="NC", pin_type="passive"),
    ]

    cache_file = tmp_path / "kicad_pins_cache.json"

    class _FakeLibs:
        symbols_dir = sym_dir

    with (
        patch("prompt2gerber.kicad.indexer.find_kicad_cli", return_value=Path("kicad-cli")),
        patch("prompt2gerber.kicad.indexer.find_kicad_libraries", return_value=_FakeLibs()),
        patch("prompt2gerber.kicad.indexer.get_kicad_version", return_value="10.0.8"),
    ):
        first = get_symbol_pins("Demo:ChildIC", cache_path=cache_file)
        assert cache_file.is_file()
        # Remove source file to prove second call is served purely from cache.
        sym_file.unlink()
        second = get_symbol_pins("Demo:ChildIC", cache_path=cache_file)

    assert first == second == direct


def test_cli_pins_json_output() -> None:
    """`prompt2gerber pins --json` emits structured pin list."""
    fake_pins = [SymbolPin(number="1", name="GND", pin_type="power_in")]
    with patch("prompt2gerber.cli.get_symbol_pins", return_value=fake_pins):
        res = runner.invoke(app, ["pins", "RF_Module:ESP32-C6-MINI-1", "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload == {
        "symbol": "RF_Module:ESP32-C6-MINI-1",
        "pins": [{"number": "1", "name": "GND", "type": "power_in"}],
    }
