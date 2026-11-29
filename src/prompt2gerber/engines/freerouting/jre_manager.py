"""Portable runtime manager for Java (JRE 25+) and FreeRouting CLI JAR."""

from __future__ import annotations

import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

from platformdirs import user_cache_dir

FREEROUTING_VERSION = "2.4.1"
FREEROUTING_JAR_URL = (
    f"https://github.com/freerouting/freerouting/releases/download/v{FREEROUTING_VERSION}/"
    f"freerouting-{FREEROUTING_VERSION}.jar"
)
ADOPTIUM_JRE_URL = (
    "https://api.adoptium.net/v3/binary/latest/25/ga/windows/x64/jre/hotspot/normal/eclipse"
)
HTTP_HEADERS = {
    "User-Agent": "prompt2gerber/0.1.0",
}
MIN_JAVA_MAJOR = 25
MIN_JAR_SIZE_BYTES = 10 * 1024 * 1024


def get_default_runtime_dir() -> Path:
    """Return the centralized user cache directory for the FreeRouting runtime."""
    return Path(user_cache_dir("prompt2gerber")) / "runtime"


def _download_file(url: str, dest_path: Path) -> None:
    """Download a file atomically using a temporary `.tmp` sibling."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")

    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req) as resp, open(temp_path, "wb") as out_file:
        shutil.copyfileobj(resp, out_file, length=64 * 1024)

    if dest_path.exists():
        dest_path.unlink()
    temp_path.rename(dest_path)


def find_system_java() -> Path | None:
    """Return the system `java` binary if its major version is >= 25."""
    java_bin = shutil.which("java")
    if not java_bin:
        return None
    try:
        proc = subprocess.run(
            [java_bin, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        output = proc.stderr or proc.stdout
        for line in output.splitlines():
            if "version" in line.lower():
                tokens = line.split('"')
                if len(tokens) >= 2:
                    ver_str = tokens[1]
                    major = int(ver_str.split(".")[0].split("-")[0])
                    if major >= MIN_JAVA_MAJOR:
                        return Path(java_bin)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def find_cached_java(runtime_dir: Path | None = None) -> Path | None:
    """Locate a cached portable `java.exe` inside the runtime directory."""
    target_dir = (runtime_dir or get_default_runtime_dir()) / "jre25"
    if not target_dir.is_dir():
        return None
    for candidate in target_dir.rglob("java.exe"):
        if candidate.is_file():
            return candidate
    return None


def inspect_java(runtime_dir: Path | None = None) -> Path | None:
    """Return an available Java 25+ binary (system or cached) without downloading."""
    return find_system_java() or find_cached_java(runtime_dir)


def inspect_freerouting_jar(runtime_dir: Path | None = None) -> Path | None:
    """Return the cached FreeRouting JAR path if present and valid without downloading."""
    target_dir = runtime_dir or get_default_runtime_dir()
    jar_target = target_dir / f"freerouting-{FREEROUTING_VERSION}.jar"
    if jar_target.is_file() and jar_target.stat().st_size > MIN_JAR_SIZE_BYTES:
        return jar_target
    return None


def ensure_java(runtime_dir: Path | None = None, force_portable: bool = False) -> Path:
    """Ensure a Java 25+ binary is available, downloading portable Temurin JRE if needed."""
    target_dir = runtime_dir or get_default_runtime_dir()
    if not force_portable:
        sys_java = find_system_java()
        if sys_java:
            return sys_java

    cached_java = find_cached_java(target_dir)
    if cached_java:
        return cached_java

    zip_target = target_dir / "jre25.zip"
    _download_file(ADOPTIUM_JRE_URL, zip_target)

    jre_extract_dir = target_dir / "jre25"
    jre_extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_target, "r") as zf:
        zf.extractall(jre_extract_dir)

    try:
        zip_target.unlink()
    except OSError:
        pass

    cached_java = find_cached_java(target_dir)
    if not cached_java:
        raise RuntimeError(f"Failed to locate java.exe after extracting into {jre_extract_dir}")
    return cached_java


def ensure_freerouting_jar(runtime_dir: Path | None = None) -> Path:
    """Ensure the FreeRouting standalone JAR is cached locally."""
    target_dir = runtime_dir or get_default_runtime_dir()
    existing = inspect_freerouting_jar(target_dir)
    if existing:
        return existing

    jar_target = target_dir / f"freerouting-{FREEROUTING_VERSION}.jar"
    _download_file(FREEROUTING_JAR_URL, jar_target)
    return jar_target


def ensure_environment(
    runtime_dir: Path | None = None,
    force_portable: bool = False,
) -> tuple[Path, Path]:
    """Ensure both Java 25+ and FreeRouting JAR are available, returning `(java_bin, jar_path)`."""
    target_dir = runtime_dir or get_default_runtime_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    return (
        ensure_java(target_dir, force_portable=force_portable),
        ensure_freerouting_jar(target_dir),
    )


def clean_runtime_cache(runtime_dir: Path | None = None) -> tuple[bool, Path]:
    """Remove the cached FreeRouting/JRE runtime directory if it exists."""
    target_dir = runtime_dir or get_default_runtime_dir()
    if target_dir.exists():
        shutil.rmtree(target_dir)
        return True, target_dir
    return False, target_dir
