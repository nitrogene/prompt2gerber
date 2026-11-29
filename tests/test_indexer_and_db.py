"""Unit tests for the lazy KiCad indexer and `data/components/` database."""

from __future__ import annotations

from pathlib import Path

from prompt2gerber.kicad.indexer import build_kicad_index, search_kicad_index
from prompt2gerber.schemas import load_component_db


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
