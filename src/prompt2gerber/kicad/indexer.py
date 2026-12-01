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


def get_default_pins_cache_path() -> Path:
    """Return the path to the lazy KiCad symbol pinout cache file."""
    return Path(user_cache_dir("prompt2gerber")) / "kicad_pins_cache.json"


@dataclass(frozen=True)
class SymbolPin:
    """Single pin extracted from a KiCad `.kicad_sym` symbol definition."""

    number: str
    name: str
    pin_type: str = "unspecified"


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


_PIN_HEADER_RE = re.compile(r"^\(pin\s+([A-Za-z0-9_]+)")
_PIN_NAME_RE = re.compile(r'\(name\s+"((?:[^"\\]|\\.)*)"')
_PIN_NUMBER_RE = re.compile(r'\(number\s+"((?:[^"\\]|\\.)*)"')
_EXTENDS_RE = re.compile(r'\(extends\s+"((?:[^"\\]|\\.)*)"\)')


def _find_balanced_block(text: str, start_idx: int) -> tuple[str, int]:
    """Return the balanced S-expression starting at `start_idx` and its end index."""
    depth = 0
    in_string = False
    escaped = False
    n = len(text)
    for i in range(start_idx, n):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start_idx : i + 1], i + 1
    return text[start_idx:], n


def _extract_symbol_block(text: str, symbol_name: str) -> str | None:
    """Locate the top-level `(symbol "<symbol_name>" ...)` block in a `.kicad_sym` file."""
    needle = f'(symbol "{symbol_name}"'
    pos = 0
    while True:
        idx = text.find(needle, pos)
        if idx == -1:
            return None
        after_idx = idx + len(needle)
        if after_idx < len(text) and text[after_idx] in (" ", "\t", "\r", "\n"):
            block, _ = _find_balanced_block(text, idx)
            return block
        pos = after_idx


def _natural_pin_sort_key(pin: SymbolPin) -> tuple[int, int, str]:
    """Sort numeric pins numerically first, then alphanumeric pins."""
    if pin.number.isdigit():
        return (0, int(pin.number), pin.number)
    return (1, 0, pin.number)


def extract_symbol_pins_from_file(sym_file: Path, symbol_name: str) -> list[SymbolPin]:
    """Extract all pins for `symbol_name` from `sym_file` in O(N) without regex backtracking."""
    text = sym_file.read_text(encoding="utf-8", errors="replace")
    seen_symbols: set[str] = set()
    blocks: list[str] = []
    current: str | None = symbol_name

    while current and current not in seen_symbols:
        seen_symbols.add(current)
        block = _extract_symbol_block(text, current)
        if block is None:
            if current == symbol_name:
                raise KeyError(f"Symbol '{symbol_name}' not found in {sym_file}")
            break
        blocks.append(block)
        ext_match = _EXTENDS_RE.search(block)
        current = ext_match.group(1) if ext_match else None

    pins_by_num: dict[str, SymbolPin] = {}
    # Process parent first so child overrides win if any.
    for block in reversed(blocks):
        pos = 0
        while True:
            idx = block.find("(pin ", pos)
            if idx == -1:
                break
            pin_block, end_idx = _find_balanced_block(block, idx)
            pos = end_idx
            header_m = _PIN_HEADER_RE.match(pin_block)
            name_m = _PIN_NAME_RE.search(pin_block)
            num_m = _PIN_NUMBER_RE.search(pin_block)
            if num_m:
                pin = SymbolPin(
                    number=num_m.group(1),
                    name=name_m.group(1) if name_m else "~",
                    pin_type=header_m.group(1) if header_m else "unspecified",
                )
                pins_by_num[pin.number] = pin

    return sorted(pins_by_num.values(), key=_natural_pin_sort_key)


def get_symbol_pins(
    symbol_id: str,
    cache_path: Path | None = None,
    force_rebuild: bool = False,
) -> list[SymbolPin]:
    """Return cached KiCad pinout for `Lib:Symbol`, parsing `<Lib>.kicad_sym` lazily on miss."""
    if ":" not in symbol_id:
        raise ValueError(f"Invalid symbol identifier '{symbol_id}'. Expected 'Library:Symbol'.")
    lib_name, symbol_name = symbol_id.split(":", 1)

    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found. Run `prompt2gerber doctor` for details.")
    libs = find_kicad_libraries(kicad_cli)
    if libs.symbols_dir is None:
        raise RuntimeError("KiCad standard libraries not found. Run `prompt2gerber doctor` for details.")

    version = get_kicad_version(kicad_cli) or "unknown"
    target = cache_path or get_default_pins_cache_path()

    cache_data: dict[str, object] = {
        "kicad_version": version,
        "symbols_dir": str(libs.symbols_dir),
        "symbols": {},
    }
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if (
                raw.get("kicad_version") == version
                and raw.get("symbols_dir") == str(libs.symbols_dir)
                and isinstance(raw.get("symbols"), dict)
            ):
                cache_data = raw
        except (OSError, ValueError, TypeError):
            pass

    cached_symbols = cache_data["symbols"]
    assert isinstance(cached_symbols, dict)
    if not force_rebuild and symbol_id in cached_symbols:
        return [SymbolPin(**entry) for entry in cached_symbols[symbol_id]]

    sym_file = libs.symbols_dir / f"{lib_name}.kicad_sym"
    if not sym_file.is_file():
        raise FileNotFoundError(f"KiCad symbol library '{lib_name}.kicad_sym' not found in {libs.symbols_dir}")

    pins = extract_symbol_pins_from_file(sym_file, symbol_name)
    cached_symbols[symbol_id] = [asdict(pin) for pin in pins]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cache_data, indent=2), encoding="utf-8")
    return pins
