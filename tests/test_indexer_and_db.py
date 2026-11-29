"""Unit tests for the lazy KiCad indexer and `data/components/` database."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.kicad.indexer import build_kicad_index, search_kicad_index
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
    assert all(comp.reviewed_by_human for comp in catalog.values())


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
            "reviewed_by_human": True,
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

    sample = Path("data/components/tps54331dr.json")
    res_val = runner.invoke(app, ["components", "validate", str(sample)])
    assert res_val.exit_code == 0
    assert "[OK] TPS54331DR" in res_val.stdout


def test_ensure_datasheet_lazy_and_parallel(tmp_path: Path) -> None:
    """`ensure_datasheet` downloads once and serves subsequent calls from cache."""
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

    with patch(
        "prompt2gerber.schemas.component_db.urllib.request.urlopen",
        return_value=_FakePdfResp(b"%PDF-1.4 demo"),
    ) as mock_open:
        first = ensure_datasheet(comp, datasheets_dir=tmp_path)
        second = ensure_datasheet(comp, datasheets_dir=tmp_path)

    assert first == second
    assert first.read_bytes() == b"%PDF-1.4 demo"
    assert mock_open.call_count == 1

    downloaded, errors = download_datasheets_parallel([comp], datasheets_dir=tmp_path)
    assert errors == {}
    assert downloaded["TJA1051T/3/1J"] == first
