"""Discovery utilities for KiCad CLI and standard symbol/footprint libraries on Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class KiCadLibraries:
    """Paths to KiCad standard symbol and footprint directories."""

    symbols_dir: Path | None
    footprints_dir: Path | None
    symbol_count: int
    footprint_lib_count: int


def _version_sort_key(path: Path) -> tuple[int, ...]:
    """Extract numeric version tuple from `<root>/KiCad/<ver>/bin/kicad-cli.exe`."""
    ver_dir = path.parent.parent.name
    parts: list[int] = []
    for token in ver_dir.split("."):
        try:
            parts.append(int(token))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _is_windows() -> bool:
    return os.name == "nt"


def find_kicad_cli() -> Path | None:
    """Locate the `kicad-cli` executable in PATH or standard Windows install locations."""
    in_path = shutil.which("kicad-cli")
    if in_path:
        return Path(in_path)

    if _is_windows():
        roots: list[Path] = []
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            roots.append(Path(local_app_data) / "Programs" / "KiCad")
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        roots.append(Path(program_files) / "KiCad")
        program_files_x86 = os.environ.get("ProgramFiles(x86)")
        if program_files_x86:
            roots.append(Path(program_files_x86) / "KiCad")

        candidates: list[Path] = []
        for kicad_root in roots:
            if kicad_root.is_dir():
                candidates.extend(c for c in kicad_root.glob("*/bin/kicad-cli.exe") if c.is_file())
        if candidates:
            candidates.sort(key=_version_sort_key, reverse=True)
            return candidates[0]

    return None


def get_kicad_version(kicad_cli: Path) -> str | None:
    """Return the version string reported by `kicad-cli --version`."""
    try:
        proc = subprocess.run(
            [str(kicad_cli), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            output = (proc.stdout or proc.stderr).strip()
            return output.splitlines()[0] if output else None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _resolve_kicad_share_dir(kicad_cli: Path | None) -> Path | None:
    """Infer `<kicad_root>/share/kicad` from the `kicad-cli` executable path."""
    if kicad_cli is None:
        return None
    # Typical layout: <root>/bin/kicad-cli.exe -> <root>/share/kicad
    share_dir = kicad_cli.parent.parent / "share" / "kicad"
    return share_dir if share_dir.is_dir() else None


def find_kicad_libraries(kicad_cli: Path | None = None) -> KiCadLibraries:
    """Locate KiCad standard symbol and footprint directories and count entries."""
    share_dir = _resolve_kicad_share_dir(kicad_cli)

    symbols_dir: Path | None = None
    for env_key in ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD8_SYMBOL_DIR", "KICAD_SYMBOL_DIR"):
        env_val = os.environ.get(env_key)
        if env_val and Path(env_val).is_dir():
            symbols_dir = Path(env_val)
            break
    if symbols_dir is None and share_dir is not None:
        candidate = share_dir / "symbols"
        if candidate.is_dir():
            symbols_dir = candidate

    footprints_dir: Path | None = None
    for env_key in (
        "KICAD10_FOOTPRINT_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD8_FOOTPRINT_DIR",
        "KICAD_FOOTPRINT_DIR",
    ):
        env_val = os.environ.get(env_key)
        if env_val and Path(env_val).is_dir():
            footprints_dir = Path(env_val)
            break
    if footprints_dir is None and share_dir is not None:
        candidate = share_dir / "footprints"
        if candidate.is_dir():
            footprints_dir = candidate

    symbol_count = len(list(symbols_dir.glob("*.kicad_sym"))) if symbols_dir else 0
    footprint_lib_count = len(list(footprints_dir.glob("*.pretty"))) if footprints_dir else 0

    return KiCadLibraries(
        symbols_dir=symbols_dir,
        footprints_dir=footprints_dir,
        symbol_count=symbol_count,
        footprint_lib_count=footprint_lib_count,
    )
