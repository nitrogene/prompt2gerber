"""Unit tests for KiCad toolchain discovery helpers (`kicad/discovery.py`)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from prompt2gerber.kicad.discovery import (
    _version_sort_key,
    find_kicad_cli,
    find_kicad_libraries,
    get_kicad_version,
)


def test_version_sort_key_orders_semver_like_paths() -> None:
    paths = [
        Path("KiCad/8.0/bin/kicad-cli.exe"),
        Path("KiCad/10.0/bin/kicad-cli.exe"),
        Path("KiCad/9.2/bin/kicad-cli.exe"),
    ]
    ordered = sorted(paths, key=_version_sort_key, reverse=True)
    assert ordered[0].parent.parent.name == "10.0"


def test_get_kicad_version_parses_stdout_and_handles_failure() -> None:
    with patch(
        "prompt2gerber.kicad.discovery.subprocess.run",
        return_value=type("P", (), {"returncode": 0, "stdout": "10.0.8\n"})(),
    ):
        assert get_kicad_version(Path("kicad-cli")) == "10.0.8"

    with patch(
        "prompt2gerber.kicad.discovery.subprocess.run",
        return_value=type("P", (), {"returncode": 1, "stdout": ""})(),
    ):
        assert get_kicad_version(Path("kicad-cli")) is None


def test_find_kicad_cli_and_libraries_respect_env_overrides(tmp_path: Path, monkeypatch) -> None:
    sym_dir = tmp_path / "symbols"
    fp_dir = tmp_path / "footprints"
    sym_dir.mkdir()
    fp_dir.mkdir()
    (sym_dir / "Device.kicad_sym").write_text("(kicad_symbol_lib)", encoding="utf-8")
    (fp_dir / "Resistor_SMD.pretty").mkdir()
    fake_cli = tmp_path / "kicad-cli"
    fake_cli.write_text("", encoding="utf-8")

    monkeypatch.setenv("KICAD10_SYMBOL_DIR", str(sym_dir))
    monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(fp_dir))
    with patch("prompt2gerber.kicad.discovery.shutil.which", return_value=str(fake_cli)):
        assert find_kicad_cli() == fake_cli

    libs = find_kicad_libraries(kicad_cli=None)
    assert libs.symbols_dir == sym_dir
    assert libs.footprints_dir == fp_dir
    assert libs.symbol_count == 1
    assert libs.footprint_lib_count == 1
