"""Portable FastRoute Rust binary manager (Windows, macOS, Linux)."""

from __future__ import annotations

import hashlib
import logging
import platform
import shutil
import stat
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from platformdirs import user_cache_dir

logger = logging.getLogger("prompt2gerber.routing.fastroute_manager")

FASTROUTE_VERSION = "0.2.0"
_BASE_URL = f"https://github.com/parisxmas/fastroute/releases/download/v{FASTROUTE_VERSION}"
_DOWNLOAD_TIMEOUT_SEC = 60
_DOWNLOAD_RETRIES = 3
_DOWNLOAD_BACKOFF_SEC = 1.5

FASTROUTE_SHA256: dict[str, str] = {
    "fastroute-0.2.0-linux-arm64.tar.gz": "22cd2f7eca612b7070dad75b79fe5a289002facc333c5cb18d688089099b912a",
    "fastroute-0.2.0-linux-x64.tar.gz": "12b19baa7d255c9583392e2ee8a44f17e240668c6069948c91b9a507d6328745",
    "fastroute-0.2.0-macos-arm64.tar.gz": "b016baa14c1c40e7307929365616de5c15e1cfabdab28ceb6f217303b1244c45",
    "fastroute-0.2.0-macos-x64.tar.gz": "0ef5444140c7cfb33bc8ae96a0b63942d710e87882b81f628af8f5288fdd641b",
    "fastroute-0.2.0-windows-arm64.zip": "02146b5407fcd2b12c0aa99f8b0f09761fb32288084fca69f19c1b728f01d7ea",
    "fastroute-0.2.0-windows-x64.zip": "f39a49621c0c70a1402b8ec82cff8080c4ad961f25e545c159d3bf269414cdaf",
}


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
    """Return pinned cached `fastroute` binary, or fall back to PATH with a warning."""
    _, exe_name = _platform_asset_name()
    base = Path(runtime_dir) if runtime_dir else get_default_runtime_dir()
    install_dir = base / f"fastroute-{FASTROUTE_VERSION}"
    if install_dir.is_dir():
        matches = list(install_dir.rglob(exe_name))
        if matches:
            return matches[0]

    in_path = shutil.which(exe_name)
    if in_path:
        logger.warning(
            "Using FastRoute executable from PATH (%s) without SHA-256 verification; "
            "expected pinned version %s.",
            in_path,
            FASTROUTE_VERSION,
        )
        return Path(in_path)
    return None


def _verify_sha256(file_path: Path, expected_digest: str) -> None:
    """Verify SHA-256 digest of a downloaded archive before extraction."""
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    actual = h.hexdigest().lower()
    if actual != expected_digest.lower():
        raise ValueError(
            f"SHA-256 mismatch for {file_path.name}: expected {expected_digest}, got {actual}"
        )


def _safe_extract_zip(archive_path: Path, install_dir: Path) -> None:
    """Extract zip archive while rejecting path-traversal entries."""
    dest_root = install_dir.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_root / member.filename).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"Unsafe zip entry path: {member.filename}")
        zf.extractall(dest_root)


def _download_file_with_retries(url: str, dest_path: Path) -> None:
    """Download `url` to `dest_path` in streaming chunks with bounded retries."""
    last_exc: Exception | None = None
    for attempt in range(1, _DOWNLOAD_RETRIES + 1):
        try:
            with (
                urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_SEC) as resp,
                dest_path.open("wb") as out_f,
            ):
                shutil.copyfileobj(resp, out_f, length=65536)
            return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            dest_path.unlink(missing_ok=True)
            if attempt < _DOWNLOAD_RETRIES:
                delay = _DOWNLOAD_BACKOFF_SEC * attempt
                logger.warning(
                    "FastRoute download attempt %d/%d failed (%s); retrying in %.1fs...",
                    attempt,
                    _DOWNLOAD_RETRIES,
                    exc,
                    delay,
                )
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def ensure_fastroute_binary(runtime_dir: Path | None = None) -> Path:
    """Ensure `fastroute` binary is available locally, downloading on demand if missing."""
    existing = inspect_fastroute_runtime(runtime_dir=runtime_dir)
    if existing is not None and existing.is_file():
        return existing

    asset_name, exe_name = _platform_asset_name()
    expected_sha256 = FASTROUTE_SHA256.get(asset_name)
    if not expected_sha256:
        raise RuntimeError(f"No pinned SHA-256 checksum for FastRoute asset '{asset_name}'")

    base = Path(runtime_dir) if runtime_dir else get_default_runtime_dir()
    install_dir = base / f"fastroute-{FASTROUTE_VERSION}"
    install_dir.mkdir(parents=True, exist_ok=True)
    archive_path = install_dir / asset_name
    url = f"{_BASE_URL}/{asset_name}"

    logger.info("Downloading FastRoute v%s from %s...", FASTROUTE_VERSION, url)
    try:
        _download_file_with_retries(url, archive_path)
        _verify_sha256(archive_path, expected_sha256)

        if asset_name.endswith(".zip"):
            _safe_extract_zip(archive_path, install_dir)
        else:
            with tarfile.open(archive_path, "r:gz") as tf:
                tf.extractall(install_dir, filter="data")
    finally:
        archive_path.unlink(missing_ok=True)

    matches = list(install_dir.rglob(exe_name))
    if not matches:
        raise FileNotFoundError(f"'{exe_name}' not found inside extracted {asset_name}")

    exe_path = matches[0]
    if platform.system().lower() != "windows":
        exe_path.chmod(exe_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe_path
