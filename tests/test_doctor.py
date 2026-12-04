"""Unit tests for KiCad discovery, FreeRouting runtime inspection, and `doctor` CLI."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.doctor import CheckResult
from prompt2gerber.engines.freerouting.fastroute_manager import (
    clean_runtime_cache,
    inspect_fastroute_runtime,
)
from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries, find_kicad_python

runner = CliRunner()


def test_find_kicad_cli_from_program_files(tmp_path: Path, monkeypatch) -> None:
    """Locate the highest versioned `kicad-cli.exe` across Windows install locations."""
    monkeypatch.setattr("prompt2gerber.kicad.discovery.shutil.which", lambda _: None)
    monkeypatch.setattr("prompt2gerber.kicad.discovery._is_windows", lambda: True)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))

    v9_cli = tmp_path / "KiCad" / "9.0" / "bin" / "kicad-cli.exe"
    v10_cli = tmp_path / "KiCad" / "10.0" / "bin" / "kicad-cli.exe"
    v9_cli.parent.mkdir(parents=True)
    v10_cli.parent.mkdir(parents=True)
    v9_cli.write_text("", encoding="utf-8")
    v10_cli.write_text("", encoding="utf-8")

    assert find_kicad_cli() == v10_cli


def test_find_kicad_cli_from_localappdata(tmp_path: Path, monkeypatch) -> None:
    """Locate per-user `winget` KiCad install under `%LOCALAPPDATA%\\Programs\\KiCad`."""
    monkeypatch.setattr("prompt2gerber.kicad.discovery.shutil.which", lambda _: None)
    monkeypatch.setattr("prompt2gerber.kicad.discovery._is_windows", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "empty_pf"))

    v10_cli = tmp_path / "Programs" / "KiCad" / "10.0" / "bin" / "kicad-cli.exe"
    v10_cli.parent.mkdir(parents=True)
    v10_cli.write_text("", encoding="utf-8")

    assert find_kicad_cli() == v10_cli


def test_find_kicad_libraries_from_cli_root(tmp_path: Path, monkeypatch) -> None:
    """Count symbol and footprint libraries relative to the KiCad install root."""
    for env_key in (
        "KICAD9_SYMBOL_DIR",
        "KICAD8_SYMBOL_DIR",
        "KICAD_SYMBOL_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD8_FOOTPRINT_DIR",
        "KICAD_FOOTPRINT_DIR",
    ):
        monkeypatch.delenv(env_key, raising=False)

    kicad_cli = tmp_path / "bin" / "kicad-cli.exe"
    kicad_cli.parent.mkdir(parents=True)
    kicad_cli.write_text("", encoding="utf-8")

    symbols_dir = tmp_path / "share" / "kicad" / "symbols"
    footprints_dir = tmp_path / "share" / "kicad" / "footprints"
    symbols_dir.mkdir(parents=True)
    footprints_dir.mkdir(parents=True)
    (symbols_dir / "Device.kicad_sym").write_text("", encoding="utf-8")
    (footprints_dir / "Resistor_SMD.pretty").mkdir()

    libs = find_kicad_libraries(kicad_cli)
    assert libs.symbols_dir == symbols_dir
    assert libs.footprints_dir == footprints_dir
    assert libs.symbol_count == 1
    assert libs.footprint_lib_count == 1


def test_find_kicad_macos_shared_support_and_python(tmp_path: Path, monkeypatch) -> None:
    """Resolve macOS `SharedSupport` libraries and bundled `Frameworks/Python.framework` python3."""
    for env_key in (
        "KICAD10_SYMBOL_DIR",
        "KICAD9_SYMBOL_DIR",
        "KICAD8_SYMBOL_DIR",
        "KICAD_SYMBOL_DIR",
        "KICAD10_FOOTPRINT_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD8_FOOTPRINT_DIR",
        "KICAD_FOOTPRINT_DIR",
    ):
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.setattr("prompt2gerber.kicad.discovery._is_windows", lambda: False)
    monkeypatch.setattr("prompt2gerber.kicad.discovery._is_macos", lambda: True)

    contents = tmp_path / "KiCad.app" / "Contents"
    kicad_cli = contents / "MacOS" / "kicad-cli"
    kicad_cli.parent.mkdir(parents=True)
    kicad_cli.write_text("", encoding="utf-8")

    sym_dir = contents / "SharedSupport" / "symbols"
    fp_dir = contents / "SharedSupport" / "footprints"
    sym_dir.mkdir(parents=True)
    fp_dir.mkdir(parents=True)
    (sym_dir / "Device.kicad_sym").write_text("", encoding="utf-8")
    (fp_dir / "Resistor_SMD.pretty").mkdir()

    mac_py = contents / "Frameworks" / "Python.framework" / "Versions" / "Current" / "bin" / "python3"
    mac_py.parent.mkdir(parents=True)
    mac_py.write_text("", encoding="utf-8")

    libs = find_kicad_libraries(kicad_cli)
    assert libs.symbols_dir == sym_dir
    assert libs.footprints_dir == fp_dir
    assert find_kicad_python(kicad_cli) == mac_py


def test_inspect_fastroute_runtime(tmp_path: Path, monkeypatch) -> None:
    """Detect cached FastRoute binary without downloading."""
    monkeypatch.setattr("prompt2gerber.engines.freerouting.fastroute_manager.shutil.which", lambda _: None)
    assert inspect_fastroute_runtime(tmp_path) is None

    from prompt2gerber.engines.freerouting.fastroute_manager import (
        FASTROUTE_VERSION,
        _platform_asset_name,
    )

    _, exe_name = _platform_asset_name()
    exe_path = tmp_path / f"fastroute-{FASTROUTE_VERSION}" / exe_name
    exe_path.parent.mkdir(parents=True)
    exe_path.write_text("", encoding="utf-8")

    assert inspect_fastroute_runtime(tmp_path) == exe_path


def test_cli_version() -> None:
    """`prompt2gerber --version` prints version and exits 0."""
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "prompt2gerber" in result.stdout


def test_cli_doctor_json_exit_codes() -> None:
    """`prompt2gerber doctor --json` returns exit code 0 when ok and 1 when missing."""
    ok_checks = [CheckResult(name="python", ok=True, detail="Python 3.12")]
    with patch("prompt2gerber.cli.run_doctor", return_value=ok_checks):
        res_ok = runner.invoke(app, ["doctor", "--json"])
    assert res_ok.exit_code == 0
    assert json.loads(res_ok.stdout)["ok"] is True

    fail_checks = [
        CheckResult(name="python", ok=True, detail="Python 3.12"),
        CheckResult(name="kicad-cli", ok=False, detail="missing", hint="winget install KiCad.KiCad"),
    ]
    with patch("prompt2gerber.cli.run_doctor", return_value=fail_checks):
        res_fail = runner.invoke(app, ["doctor", "--json"])
    assert res_fail.exit_code == 1
    payload = json.loads(res_fail.stdout)
    assert payload["ok"] is False
    assert payload["checks"][1]["name"] == "kicad-cli"


def test_clean_runtime_cache(tmp_path: Path) -> None:
    """`clean_runtime_cache` removes the cache directory when present."""
    cache_dir = tmp_path / "runtime"
    assert clean_runtime_cache(cache_dir) == (False, cache_dir)

    cache_dir.mkdir(parents=True)
    (cache_dir / "dummy.jar").write_text("x", encoding="utf-8")
    assert clean_runtime_cache(cache_dir) == (True, cache_dir)
    assert not cache_dir.exists()


def test_cli_cache_clean(tmp_path: Path) -> None:
    """`prompt2gerber cache clean` reports cleanup via CLI."""
    cache_dir = tmp_path / "runtime"
    with patch("prompt2gerber.cli.clean_runtime_cache", return_value=(True, cache_dir)):
        result = runner.invoke(app, ["cache", "clean"])
    assert result.exit_code == 0
    assert "Removed cache directory" in result.stdout
