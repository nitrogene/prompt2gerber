"""Lazy-cached searchable index of KiCad standard symbols and footprints."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from platformdirs import user_cache_dir

from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries, get_kicad_version

_TOP_LEVEL_SYMBOL_RE = re.compile(r'^\s*\(symbol\s+"([^"]+)"', re.MULTILINE)


@dataclass(frozen=True)
class KiCadIndex:
    """Cached index of KiCad symbol (`Lib:Name`) and footprint (`Lib:Name`) identifiers."""

    kicad_version: str
    symbols_dir: str
    footprints_dir: str
    symbols: list[str]
    footprints: list[str]


def get_default_index_path() -> Path:
    """Return the path to the lazy KiCad index cache file."""
    return Path(user_cache_dir("prompt2gerber")) / "kicad_index.json"


def _scan_symbols(symbols_dir: Path) -> list[str]:
    """Extract top-level `Lib:Symbol` entries from all `.kicad_sym` files."""
    entries: list[str] = []
    for sym_file in sorted(symbols_dir.glob("*.kicad_sym")):
        lib_name = sym_file.stem
        text = sym_file.read_text(encoding="utf-8", errors="replace")
        for match in _TOP_LEVEL_SYMBOL_RE.finditer(text):
            name = match.group(1)
            # KiCad sub-unit names look like `R_0_1` or `R_1_1`; keep only root symbols.
            if re.search(r"_\d+_\d+$", name):
                continue
            entries.append(f"{lib_name}:{name}")
    return entries


def _scan_footprints(footprints_dir: Path) -> list[str]:
    """Extract `Lib:Footprint` entries from all `.pretty` directories."""
    entries: list[str] = []
    for pretty_dir in sorted(footprints_dir.glob("*.pretty")):
        if not pretty_dir.is_dir():
            continue
        lib_name = pretty_dir.stem
        for mod_file in sorted(pretty_dir.glob("*.kicad_mod")):
            entries.append(f"{lib_name}:{mod_file.stem}")
    return entries


def build_kicad_index(
    symbols_dir: Path,
    footprints_dir: Path,
    kicad_version: str = "unknown",
    cache_path: Path | None = None,
) -> KiCadIndex:
    """Scan KiCad symbol/footprint directories and persist the index to disk."""
    index = KiCadIndex(
        kicad_version=kicad_version,
        symbols_dir=str(symbols_dir),
        footprints_dir=str(footprints_dir),
        symbols=_scan_symbols(symbols_dir),
        footprints=_scan_footprints(footprints_dir),
    )
    target = cache_path or get_default_index_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(index)), encoding="utf-8")
    return index


def get_or_build_kicad_index(
    cache_path: Path | None = None,
    force_rebuild: bool = False,
) -> KiCadIndex:
    """Return the cached KiCad index, building it lazily if missing or stale."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")

    libs = find_kicad_libraries(kicad_cli)
    if libs.symbols_dir is None or libs.footprints_dir is None:
        raise RuntimeError("KiCad standard libraries not found. Run `prompt2gerber doctor` for details.")

    version = get_kicad_version(kicad_cli) or "unknown"
    target = cache_path or get_default_index_path()

    if not force_rebuild and target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if (
                raw.get("kicad_version") == version
                and raw.get("symbols_dir") == str(libs.symbols_dir)
                and raw.get("footprints_dir") == str(libs.footprints_dir)
            ):
                return KiCadIndex(**raw)
        except (OSError, ValueError, TypeError):
            pass

    return build_kicad_index(
        symbols_dir=libs.symbols_dir,
        footprints_dir=libs.footprints_dir,
        kicad_version=version,
        cache_path=target,
    )


def search_kicad_index(
    index: KiCadIndex,
    query: str,
    kind: str = "all",
    limit: int = 20,
) -> dict[str, list[str]]:
    """Case-insensitive token search over indexed KiCad symbols and footprints."""
    tokens = [tok.lower() for tok in query.split() if tok.strip()]

    def _match(items: list[str]) -> list[str]:
        if not tokens:
            return items[:limit]
        matched = [item for item in items if all(tok in item.lower() for tok in tokens)]
        return matched[:limit]

    result: dict[str, list[str]] = {}
    if kind in ("all", "symbols"):
        result["symbols"] = _match(index.symbols)
    if kind in ("all", "footprints"):
        result["footprints"] = _match(index.footprints)
    return result
