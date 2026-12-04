"""Portable FastRoute Rust binary manager (Windows, macOS, Linux)."""

from __future__ import annotations

import logging
import platform
import shutil
import stat
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from platformdirs import user_cache_dir

logger = logging.getLogger("prompt2gerber.freerouting.fastroute_manager")

FASTROUTE_VERSION = "0.1.16"
_BASE_URL = f"https://github.com/parisxmas/fastroute/releases/download/v{FASTROUTE_VERSION}"


def get_default_runtime_dir() -> Path:
    """Return the centralized user cache directory for the FastRoute runtime."""
    return Path(user_cache_dir("prompt2gerber")) / "runtime"


def clean_runtime_cache(runtime_dir: Path | None = None) -> tuple[bool, Path]:
    """Remove the cached runtime directory if it exists."""
    target_dir = runtime_dir or get_default_runtime_dir()
    if target_dir.exists():
        shutil.rmtree(target_dir)
        return True, target_dir
    return False, target_dir


def _platform_asset_name() -> tuple[str, str]:
    """Return `(archive_filename, executable_name)` for the current OS/arch."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    is_arm = "arm" in machine or "aarch64" in machine
    arch = "arm64" if is_arm else "x64"

    if system == "windows":
        return f"fastroute-{FASTROUTE_VERSION}-windows-{arch}.zip", "fastroute.exe"
    if system == "darwin":
        return f"fastroute-{FASTROUTE_VERSION}-macos-{arch}.tar.gz", "fastroute"
    if system == "linux":
        return f"fastroute-{FASTROUTE_VERSION}-linux-{arch}.tar.gz", "fastroute"
    raise RuntimeError(f"Unsupported platform for FastRoute: {system} ({machine})")


def inspect_fastroute_runtime(runtime_dir: Path | None = None) -> Path | None:
    """Return cached or PATH-installed `fastroute` binary without downloading."""
    _, exe_name = _platform_asset_name()
    in_path = shutil.which(exe_name)
    if in_path:
        return Path(in_path)

    base = Path(runtime_dir) if runtime_dir else get_default_runtime_dir()
    install_dir = base / f"fastroute-{FASTROUTE_VERSION}"
    if install_dir.is_dir():
        matches = list(install_dir.rglob(exe_name))
        if matches:
            return matches[0]
    return None


def ensure_fastroute_binary(runtime_dir: Path | None = None) -> Path:
    """Ensure `fastroute` binary is available locally, downloading on demand if missing."""
    existing = inspect_fastroute_runtime(runtime_dir=runtime_dir)
    if existing is not None and existing.is_file():
        return existing

    asset_name, exe_name = _platform_asset_name()
    base = Path(runtime_dir) if runtime_dir else get_default_runtime_dir()
    install_dir = base / f"fastroute-{FASTROUTE_VERSION}"
    install_dir.mkdir(parents=True, exist_ok=True)
    archive_path = install_dir / asset_name
    url = f"{_BASE_URL}/{asset_name}"

    logger.info("Downloading FastRoute v%s from %s...", FASTROUTE_VERSION, url)
    urllib.request.urlretrieve(url, archive_path)

    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(install_dir)
    else:
        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(install_dir)

    archive_path.unlink(missing_ok=True)
    matches = list(install_dir.rglob(exe_name))
    if not matches:
        raise FileNotFoundError(f"'{exe_name}' not found inside extracted {asset_name}")

    exe_path = matches[0]
    if platform.system().lower() != "windows":
        exe_path.chmod(exe_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe_path
