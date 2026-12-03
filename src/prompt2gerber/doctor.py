"""Environment audit (`prompt2gerber doctor`) for local toolchain dependencies."""

from __future__ import annotations

import importlib.metadata
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from prompt2gerber.engines.freerouting.fastroute_manager import (
    FASTROUTE_VERSION,
    ensure_fastroute_binary,
    inspect_fastroute_runtime,
)
from prompt2gerber.engines.freerouting.jre_manager import (
    FREEROUTING_VERSION,
    ensure_environment,
    get_default_runtime_dir,
    inspect_freerouting_jar,
    inspect_java,
)
from prompt2gerber.kicad.discovery import (
    find_kicad_cli,
    find_kicad_libraries,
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
        return CheckResult(
            name="kicad-cli",
            ok=False,
            detail="not found in PATH, %LOCALAPPDATA%\\Programs\\KiCad, or Program Files",
            hint="Install KiCad on Windows via: winget install KiCad.KiCad",
        )
    version = get_kicad_version(kicad_cli) or "unknown version"
    return CheckResult(
        name="kicad-cli",
        ok=True,
        detail=f"{version} ({kicad_cli})",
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


def _check_freerouting(setup_freerouting: bool, runtime_dir: Path | None = None) -> list[CheckResult]:
    target_dir = runtime_dir or get_default_runtime_dir()
    if setup_freerouting:
        try:
            java_bin, jar_path = ensure_environment(target_dir)
            return [
                CheckResult(name="java", ok=True, detail=f"Java 25+ ({java_bin})"),
                CheckResult(
                    name="freerouting",
                    ok=True,
                    detail=f"FreeRouting {FREEROUTING_VERSION} ({jar_path})",
                ),
            ]
        except Exception as exc:  # noqa: BLE001
            return [
                CheckResult(
                    name="freerouting-setup",
                    ok=False,
                    detail=f"setup failed: {exc}",
                    hint="Check network access and retry `prompt2gerber doctor --setup`.",
                )
            ]

    java_bin = inspect_java(target_dir)
    jar_path = inspect_freerouting_jar(target_dir)

    java_check = (
        CheckResult(name="java", ok=True, detail=f"Java 25+ ({java_bin})")
        if java_bin
        else CheckResult(
            name="java",
            ok=False,
            detail="Java 25+ not found (system or cache)",
            hint="Run `prompt2gerber doctor --setup` to download portable Temurin JRE 25.",
        )
    )
    jar_check = (
        CheckResult(
            name="freerouting",
            ok=True,
            detail=f"FreeRouting {FREEROUTING_VERSION} ({jar_path})",
        )
        if jar_path
        else CheckResult(
            name="freerouting",
            ok=False,
            detail=f"freerouting-{FREEROUTING_VERSION}.jar not cached in {target_dir}",
            hint="Run `prompt2gerber doctor --setup` to download FreeRouting CLI.",
        )
    )
    return [java_check, jar_check]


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

    exe_path = inspect_fastroute_runtime(target_dir)
    if exe_path:
        return CheckResult(
            name="fastroute",
            ok=True,
            detail=f"FastRoute {FASTROUTE_VERSION} ({exe_path})",
        )
    return CheckResult(
        name="fastroute",
        ok=False,
        detail=f"FastRoute {FASTROUTE_VERSION} not found in PATH or {target_dir}",
        hint="Run `prompt2gerber doctor --setup` to download FastRoute (auto-downloaded on first route).",
    )


def run_doctor(setup_freerouting: bool = False, runtime_dir: Path | None = None) -> list[CheckResult]:
    """Audit all external and Python dependencies required by `prompt2gerber`."""
    kicad_cli = find_kicad_cli()
    results = [
        _check_python(),
        _check_skidl(),
        _check_kicad(kicad_cli),
        _check_kicad_libraries(kicad_cli),
        _check_fastroute(setup_runtime=setup_freerouting, runtime_dir=runtime_dir),
    ]
    results.extend(_check_freerouting(setup_freerouting=setup_freerouting, runtime_dir=runtime_dir))
    return results
