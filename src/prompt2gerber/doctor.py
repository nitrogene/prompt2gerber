"""Environment audit (`prompt2gerber doctor`) for local toolchain dependencies."""

from __future__ import annotations

import importlib.metadata
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from prompt2gerber.engines.freerouting.fastroute_manager import (
    FASTROUTE_VERSION,
    ensure_fastroute_binary,
    get_default_runtime_dir,
    inspect_fastroute_runtime,
)
from prompt2gerber.kicad.discovery import (
    find_kicad_cli,
    find_kicad_libraries,
    find_kicad_python,
    get_kicad_version,
)


@dataclass(frozen=True)
class CheckResult:
    """Result of a single environment dependency check."""

    name: str
    ok: bool
    detail: str
    hint: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize the check result to a JSON-compatible dictionary."""
        return asdict(self)


def _check_python() -> CheckResult:
    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    ok = sys.version_info >= (3, 11)
    return CheckResult(
        name="python",
        ok=ok,
        detail=f"Python {version}",
        hint=None if ok else "Python 3.11+ is required.",
    )


def _check_skidl() -> CheckResult:
    try:
        version = importlib.metadata.version("skidl")
        return CheckResult(name="skidl", ok=True, detail=f"skidl {version}")
    except importlib.metadata.PackageNotFoundError:
        return CheckResult(
            name="skidl",
            ok=False,
            detail="not installed",
            hint="Reinstall prompt2gerber with `uv tool install --editable .`.",
        )


def _check_kicad(kicad_cli: Path | None) -> CheckResult:
    if kicad_cli is None:
        if sys.platform == "darwin":
            hint = "Install KiCad on macOS via: brew install --cask kicad"
            detail = "not found in PATH or /Applications/KiCad/KiCad.app"
        elif sys.platform.startswith("linux"):
            hint = "Install KiCad on Linux via your package manager (e.g. `sudo apt install kicad`)."
            detail = "not found in PATH, /usr/bin, or /usr/local/bin"
        else:
            hint = "Install KiCad on Windows via: winget install KiCad.KiCad"
            detail = "not found in PATH, %LOCALAPPDATA%\\Programs\\KiCad, or Program Files"
        return CheckResult(
            name="kicad-cli",
            ok=False,
            detail=detail,
            hint=hint,
        )
    version = get_kicad_version(kicad_cli) or "unknown version"
    return CheckResult(
        name="kicad-cli",
        ok=True,
        detail=f"{version} ({kicad_cli})",
    )


def _check_kicad_python(kicad_cli: Path | None) -> CheckResult:
    py_path = find_kicad_python(kicad_cli) if kicad_cli is not None else None
    if py_path is None:
        return CheckResult(
            name="kicad-python",
            ok=False,
            detail="bundled KiCad Python / pcbnew not found",
            hint="Ensure KiCad is installed with its Python/pcbnew scripting runtime.",
        )
    try:
        proc = subprocess.run(
            [str(py_path), "-c", "import pcbnew; print(pcbnew.Version())"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(
            name="kicad-python",
            ok=False,
            detail=f"failed to run {py_path}: {exc}",
            hint="Verify KiCad Python permissions and installation.",
        )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
        return CheckResult(
            name="kicad-python",
            ok=False,
            detail=f"pcbnew import failed ({py_path}): {err}",
            hint="Ensure KiCad's `pcbnew` module is installed and importable.",
        )
    ver = (proc.stdout or "").strip() or "ok"
    return CheckResult(
        name="kicad-python",
        ok=True,
        detail=f"pcbnew {ver} ({py_path})",
    )


def _check_kicad_libraries(kicad_cli: Path | None) -> CheckResult:
    libs = find_kicad_libraries(kicad_cli)
    if libs.symbols_dir and libs.footprints_dir:
        return CheckResult(
            name="kicad-libraries",
            ok=True,
            detail=(
                f"{libs.symbol_count} symbol libs ({libs.symbols_dir}), "
                f"{libs.footprint_lib_count} footprint libs ({libs.footprints_dir})"
            ),
        )
    return CheckResult(
        name="kicad-libraries",
        ok=False,
        detail="standard symbol/footprint libraries not found",
        hint="Install KiCad (winget install KiCad.KiCad) or set KICAD9_SYMBOL_DIR / KICAD9_FOOTPRINT_DIR.",
    )


def _check_fastroute(setup_runtime: bool, runtime_dir: Path | None = None) -> CheckResult:
    target_dir = runtime_dir or get_default_runtime_dir()
    if setup_runtime:
        try:
            exe_path = ensure_fastroute_binary(target_dir)
            return CheckResult(
                name="fastroute",
                ok=True,
                detail=f"FastRoute {FASTROUTE_VERSION} ({exe_path})",
            )
        except Exception as exc:  # noqa: BLE001
            return CheckResult(
                name="fastroute",
                ok=False,
                detail=f"setup failed: {exc}",
                hint="Check network access and retry `prompt2gerber doctor --setup`.",
            )

    found_path = inspect_fastroute_runtime(target_dir)
    if found_path:
        return CheckResult(
            name="fastroute",
            ok=True,
            detail=f"FastRoute {FASTROUTE_VERSION} ({found_path})",
        )
    return CheckResult(
        name="fastroute",
        ok=False,
        detail=f"FastRoute {FASTROUTE_VERSION} not found in PATH or {target_dir}",
        hint="Run `prompt2gerber doctor --setup` to download FastRoute (auto-downloaded on first route).",
    )


def run_doctor(setup_fastroute: bool = False, runtime_dir: Path | None = None) -> list[CheckResult]:
    """Audit all external and Python dependencies required by `prompt2gerber`."""
    kicad_cli = find_kicad_cli()
    return [
        _check_python(),
        _check_skidl(),
        _check_kicad(kicad_cli),
        _check_kicad_python(kicad_cli),
        _check_kicad_libraries(kicad_cli),
        _check_fastroute(setup_runtime=setup_fastroute, runtime_dir=runtime_dir),
    ]
