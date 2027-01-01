"""Unit tests for KiCad discovery, FastRoute runtime inspection, and `doctor` CLI."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.doctor import CheckResult
from prompt2gerber.engines.routing.fastroute_manager import (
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


def test_inspect_fastroute_runtime(tmp_path: Path, monkeypatch, caplog) -> None:
    """Prefer pinned cached FastRoute binary over PATH and warn when falling back to PATH."""
    monkeypatch.setattr("prompt2gerber.engines.routing.fastroute_manager.shutil.which", lambda _: None)
    assert inspect_fastroute_runtime(tmp_path) is None

    # Fallback to PATH logs a warning when no pinned cached binary exists
    monkeypatch.setattr(
        "prompt2gerber.engines.routing.fastroute_manager.shutil.which",
        lambda _: "/usr/local/bin/fastroute",
    )
    with caplog.at_level("WARNING", logger="prompt2gerber.routing.fastroute_manager"):
        found_path = inspect_fastroute_runtime(tmp_path)
    assert found_path == Path("/usr/local/bin/fastroute")
    assert any("without SHA-256 verification" in rec.message for rec in caplog.records)

    from prompt2gerber.engines.routing.fastroute_manager import (
        FASTROUTE_VERSION,
        _platform_asset_name,
    )

    _, exe_name = _platform_asset_name()
    exe_path = tmp_path / f"fastroute-{FASTROUTE_VERSION}" / exe_name
    exe_path.parent.mkdir(parents=True)
    exe_path.write_text("", encoding="utf-8")

    # Pinned cached binary takes precedence over PATH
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


def test_fastroute_sha256_and_zip_traversal_guards(tmp_path: Path) -> None:
    """I5 regression: FastRoute download rejects bad SHA-256 digests and zip path traversal."""
    import hashlib
    import io
    import zipfile

    import pytest

    from prompt2gerber.engines.routing.fastroute_manager import (
        FASTROUTE_SHA256,
        _platform_asset_name,
        _safe_extract_zip,
        _verify_sha256,
        ensure_fastroute_binary,
    )

    asset_name, exe_name = _platform_asset_name()
    assert asset_name in FASTROUTE_SHA256

    bad_file = tmp_path / "bad.bin"
    bad_file.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        _verify_sha256(bad_file, "0" * 64)

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../outside.txt", "pwned")
    with pytest.raises(ValueError, match="Unsafe zip entry path"):
        _safe_extract_zip(evil_zip, tmp_path / "out")

    # Verify clean download + SHA-256 verification path using a mocked urlopen response
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(exe_name, b"MZ-fake-binary")
    zip_bytes = buf.getvalue()
    digest = hashlib.sha256(zip_bytes).hexdigest()

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._buf = io.BytesIO(payload)

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    with (
        patch("prompt2gerber.engines.routing.fastroute_manager.shutil.which", return_value=None),
        patch(
            "prompt2gerber.engines.routing.fastroute_manager._platform_asset_name",
            return_value=("fastroute-0.2.0-windows-x64.zip", exe_name),
        ),
        patch.dict(FASTROUTE_SHA256, {"fastroute-0.2.0-windows-x64.zip": digest}),
        patch(
            "prompt2gerber.engines.routing.fastroute_manager.urllib.request.urlopen",
            return_value=_FakeResp(zip_bytes),
        ),
    ):
        exe = ensure_fastroute_binary(runtime_dir=tmp_path / "rt")
    assert exe.is_file()
    assert exe.read_bytes() == b"MZ-fake-binary"


def test_doctor_checks_kicad_python_and_6layer_gerber_export(tmp_path: Path) -> None:
    """I6 regression: `run_doctor` checks `kicad-python` and 6-layer Gerbers include `In3.Cu`/`In4.Cu`."""
    from types import SimpleNamespace

    from prompt2gerber.doctor import _check_kicad_python
    from prompt2gerber.kicad.pcb_adapter import export_gerbers_and_previews

    with patch("prompt2gerber.doctor.find_kicad_python", return_value=None):
        res_missing = _check_kicad_python(Path("kicad-cli"))
    assert res_missing.ok is False
    assert res_missing.name == "kicad-python"

    fake_py = tmp_path / "python.exe"
    fake_py.write_text("", encoding="utf-8")
    with (
        patch("prompt2gerber.doctor.find_kicad_python", return_value=fake_py),
        patch(
            "prompt2gerber.doctor.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="10.0.0\n", stderr=""),
        ),
    ):
        res_ok = _check_kicad_python(Path("kicad-cli"))
    assert res_ok.ok is True
    assert "pcbnew 10.0.0" in res_ok.detail

    pcb_file = tmp_path / "board.kicad_pcb"
    pcb_file.write_text("(kicad_pcb)", encoding="utf-8")
    calls: list[list[str]] = []

    def _mock_run(cmd, **_kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch("prompt2gerber.kicad.pcb_adapter._require_kicad_tools", return_value=(Path("kicad-cli"), fake_py, None)),
        patch("prompt2gerber.kicad.pcb_adapter.subprocess.run", side_effect=_mock_run),
    ):
        export_gerbers_and_previews(pcb_file, tmp_path / "gerbers", tmp_path / "reports", layers=6, export_svg=False)

    gerber_cmd = calls[0]
    layers_arg = gerber_cmd[gerber_cmd.index("--layers") + 1]
    assert "F.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,B.Cu" in layers_arg
