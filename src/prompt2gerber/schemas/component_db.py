"""Schema and loader for human-reviewed complex component definitions (`data/components/`)."""

from __future__ import annotations

import importlib.resources
import json
import re
import urllib.request
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

from platformdirs import user_cache_dir
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_GITHUB_REPO = "nitrogene/prompt2gerber"
DEFAULT_GITHUB_BRANCH = "master"

VerificationTier = Literal[
    "ai_extracted",
    "cross_verified",
    "human_verified",
    "hardware_verified",
]
VERIFIED_TIERS: frozenset[str] = frozenset(
    {"cross_verified", "human_verified", "hardware_verified"}
)


def is_verified_tier(tier: str | None) -> bool:
    """Return True for `cross_verified`, `human_verified`, or `hardware_verified`."""
    return tier in VERIFIED_TIERS


class DatasheetCitation(BaseModel):
    """Verifiable datasheet provenance pointer (page + verbatim quote or figure reference)."""

    page: int = Field(ge=1)
    quote: str | None = None
    figure: str | None = None
    section: str | None = None


class ComponentPin(BaseModel):
    """Pin definition extracted from a manufacturer datasheet."""

    number: str
    name: str
    type: str = "passive"
    description: str | None = None
    cite: DatasheetCitation | None = None


class ReferenceCircuitPart(BaseModel):
    """External component required by a datasheet typical application / reference circuit."""

    ref: str
    kind: str
    value: str
    required: bool = True
    notes: str | None = None


class ReferenceCircuitNet(BaseModel):
    """Net connecting pins (`<ref>.<pin>`, with `U1.<pin>` for the IC itself) in a reference circuit."""

    name: str
    connections: list[str] = Field(default_factory=list)


class ReferenceCircuit(BaseModel):
    """Structured typical application / reference circuit extracted from a datasheet figure."""

    id: str
    title: str | None = None
    source: DatasheetCitation
    conditions: dict[str, Any] = Field(default_factory=dict)
    parts: list[ReferenceCircuitPart] = Field(default_factory=list)
    nets: list[ReferenceCircuitNet] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ComponentDefinition(BaseModel):
    """Complex component definition stored as JSON under `data/components/`."""

    model_config = ConfigDict(extra="allow")

    mpn: str
    manufacturer: str
    family: str | None = None
    role: str
    package: str
    ordering_code: str | None = None
    package_cite: DatasheetCitation | None = None
    footprint: str
    symbol: str | None = None
    datasheet_url: str
    datasheet_revision: str | None = None
    datasheet_sha256: str | None = None
    verification_tier: VerificationTier = "ai_extracted"
    ratings: dict[str, Any] = Field(default_factory=dict)
    pins: list[ComponentPin] = Field(default_factory=list)
    reference_circuits: list[ReferenceCircuit] = Field(default_factory=list)
    schematic_guidelines: list[str] = Field(default_factory=list)
    pcb_guidelines: list[str] = Field(default_factory=list)


def _get_builtin_data_subdir(name: str) -> Path | None:
    """Locate `data/<name>/` from repo root or packaged wheel resources."""
    repo_candidate = Path(__file__).resolve().parents[3] / "data" / name
    if repo_candidate.is_dir():
        return repo_candidate

    try:
        pkg_candidate = Path(str(importlib.resources.files("prompt2gerber") / "data" / name))
        if pkg_candidate.is_dir():
            return pkg_candidate
    except (ModuleNotFoundError, TypeError):
        pass
    return None


def get_builtin_components_dir() -> Path | None:
    """Locate `data/components/` from repo root or packaged wheel resources."""
    return _get_builtin_data_subdir("components")


def get_builtin_footprints_dir() -> Path | None:
    """Locate `data/footprints/` from repo root or packaged wheel resources."""
    return _get_builtin_data_subdir("footprints")


def get_builtin_symbols_dir() -> Path | None:
    """Locate `data/symbols/` from repo root or packaged wheel resources."""
    return _get_builtin_data_subdir("symbols")


def get_cached_components_dir() -> Path:
    """Return the user cache directory for GitHub-synced component definitions."""
    return Path(user_cache_dir("prompt2gerber")) / "components"


def get_cached_datasheets_dir() -> Path:
    """Return the user cache subdirectory for lazily downloaded manufacturer datasheets."""
    return get_cached_components_dir() / "datasheets"


def _safe_filename(mpn: str) -> str:
    """Convert an MPN into a filesystem-safe stem."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", mpn).strip("_")


def ensure_datasheet(
    comp: ComponentDefinition,
    datasheets_dir: Path | None = None,
) -> Path:
    """Lazily download and cache a component's PDF datasheet via SSRF-safe `fetch_datasheet_secure`."""
    from prompt2gerber.component_lookup import fetch_datasheet_secure

    res = fetch_datasheet_secure(
        mpn=comp.mpn,
        url=comp.datasheet_url,
        datasheets_dir=datasheets_dir,
    )
    return Path(res.local_path)


def download_datasheets_parallel(
    components: list[ComponentDefinition],
    datasheets_dir: Path | None = None,
    max_workers: int = 4,
) -> tuple[dict[str, Path], dict[str, str]]:
    """Fetch datasheets in parallel, returning `(downloaded_by_mpn, errors_by_mpn)`."""
    downloaded: dict[str, Path] = {}
    errors: dict[str, str] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(ensure_datasheet, comp, datasheets_dir): comp for comp in components
        }
        for future in as_completed(future_map):
            comp = future_map[future]
            try:
                downloaded[comp.mpn] = future.result()
            except Exception as exc:  # noqa: BLE001
                errors[comp.mpn] = str(exc)

    return downloaded, errors


def approve_component_file(
    draft_path: Path,
    dest_dir: Path | None = None,
) -> tuple[ComponentDefinition, Path]:
    """Validate a human-reviewed draft, mark `verification_tier='human_verified'`, and install it."""
    raw = json.loads(draft_path.read_text(encoding="utf-8-sig"))
    raw["verification_tier"] = "human_verified"
    raw.pop("reviewed_by_human", None)
    comp = ComponentDefinition.model_validate(raw)

    target_dir = dest_dir or get_builtin_components_dir()
    if target_dir is None:
        raise RuntimeError("Could not locate `data/components/` directory. Pass `--dest`.")

    if comp.family:
        target_dir = target_dir / comp.family
    target_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9._-]+", "-", comp.mpn.lower()).strip("-")
    out_path = target_dir / f"{slug}.json"
    out_path.write_text(
        json.dumps(comp.model_dump(mode="json", exclude_none=True), indent=2) + "\n",
        encoding="utf-8",
    )
    return comp, out_path


def sync_components_from_github(
    repo: str = DEFAULT_GITHUB_REPO,
    branch: str = DEFAULT_GITHUB_BRANCH,
    target_dir: Path | None = None,
) -> tuple[list[str], Path]:
    """Download and validate `data/components/*.json` from GitHub into the local cache."""
    dest_dir = target_dir or get_cached_components_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)

    def _sync_dir(api_path: str, local_dir: Path) -> None:
        api_url = f"https://api.github.com/repos/{repo}/contents/{api_path}?ref={branch}"
        headers = {"User-Agent": "prompt2gerber/0.1.0", "Accept": "application/vnd.github+json"}
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            entries = json.loads(resp.read().decode("utf-8"))

        for entry in entries:
            name = entry.get("name", "")
            etype = entry.get("type", "")
            if etype == "dir" and isinstance(name, str) and not name.startswith("."):
                sub_dir = local_dir / name
                sub_dir.mkdir(parents=True, exist_ok=True)
                _sync_dir(f"{api_path}/{name}", sub_dir)
                continue
            download_url = entry.get("download_url")
            if not (
                isinstance(name, str)
                and name.endswith(".json")
                and name != "catalog.json"
                and isinstance(download_url, str)
            ):
                continue

            file_req = urllib.request.Request(
                download_url, headers={"User-Agent": "prompt2gerber/0.1.0"}
            )
            with urllib.request.urlopen(file_req, timeout=20) as file_resp:
                raw_text = file_resp.read().decode("utf-8")

            comp = ComponentDefinition.model_validate(json.loads(raw_text))
            (local_dir / name).write_text(raw_text, encoding="utf-8")
            synced_mpns.append(comp.mpn)

    synced_mpns: list[str] = []
    _sync_dir("data/components", dest_dir)
    return synced_mpns, dest_dir


def get_workspace_components_dir(workspace_dir: Path | None = None) -> Path:
    """Return the workspace-local `libs/components/` directory for project overrides."""
    base = Path(workspace_dir).resolve() if workspace_dir is not None else Path.cwd().resolve()
    return base / "libs" / "components"


def load_component_catalog(components_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load the candidate component index from `data/components/catalog.json`."""
    target_dir = components_dir or get_builtin_components_dir()
    if target_dir is None:
        return []
    catalog_path = target_dir / "catalog.json"
    if not catalog_path.is_file():
        return []
    try:
        raw = json.loads(catalog_path.read_text(encoding="utf-8"))
        entries = raw.get("entries", [])
        return [e for e in entries if isinstance(e, dict)]
    except (OSError, ValueError, TypeError):
        return []


def load_component_db(
    directories: list[Path] | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, ComponentDefinition]:
    """Load component JSON definitions keyed by MPN (later directories override earlier ones).

    When using the default search order (`builtin` -> `user cache` -> `workspace`),
    a stale user-cache entry will not silently downgrade a richer builtin definition
    (e.g. fewer pins or unreviewed replacing a reviewed builtin with equal/more pins).
    """
    search_dirs: list[Path] = []
    cached_dir_resolved: Path | None = None
    if directories is not None:
        search_dirs = directories
    else:
        builtin_dir = get_builtin_components_dir()
        if builtin_dir is not None:
            search_dirs.append(builtin_dir)
        cached_dir = get_cached_components_dir()
        if cached_dir.is_dir():
            cached_dir_resolved = cached_dir.resolve()
            search_dirs.append(cached_dir)
        ws_dir = get_workspace_components_dir(workspace_dir)
        if ws_dir.is_dir() and ws_dir.resolve() not in {d.resolve() for d in search_dirs}:
            search_dirs.append(ws_dir)

    catalog: dict[str, ComponentDefinition] = {}
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        is_user_cache = (
            cached_dir_resolved is not None and directory.resolve() == cached_dir_resolved
        )
        for json_file in sorted(directory.rglob("*.json")):
            if json_file.name == "catalog.json":
                continue
            data = json.loads(json_file.read_text(encoding="utf-8-sig"))
            comp = ComponentDefinition.model_validate(data)
            if is_user_cache and comp.mpn in catalog:
                existing = catalog[comp.mpn]
                stale_pins = len(comp.pins) < len(existing.pins)
                stale_review = (
                    is_verified_tier(existing.verification_tier)
                    and not is_verified_tier(comp.verification_tier)
                    and len(comp.pins) <= len(existing.pins)
                )
                if stale_pins or stale_review:
                    warnings.warn(
                        f"Ignoring stale cached component '{json_file.name}' for {comp.mpn} "
                        f"(cache: {len(comp.pins)} pins, tier={comp.verification_tier}; "
                        f"builtin: {len(existing.pins)} pins, tier={existing.verification_tier}).",
                        UserWarning,
                        stacklevel=2,
                    )
                    continue
            catalog[comp.mpn] = comp
    return catalog


def search_component_catalog(
    query: str,
    limit: int = 15,
    workspace_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Search merged catalog (`data/components/catalog.json` + GitHub cache + `libs/components/`)."""
    tokens = [tok.lower() for tok in query.split() if tok.strip()]
    catalog_entries = list(load_component_catalog())
    by_mpn_low: dict[str, dict[str, Any]] = {
        str(e.get("mpn", "")).lower(): dict(e) for e in catalog_entries
    }

    override_dirs: list[tuple[Path, str]] = []
    cached_dir = get_cached_components_dir()
    if cached_dir.is_dir():
        override_dirs.append((cached_dir, "cache"))
    ws_dir = get_workspace_components_dir(workspace_dir)
    if ws_dir.is_dir():
        override_dirs.append((ws_dir, "workspace"))

    for directory, source_tag in override_dirs:
        override_db = load_component_db([directory])
        for comp in override_db.values():
            by_mpn_low[comp.mpn.lower()] = {
                "mpn": comp.mpn,
                "manufacturer": comp.manufacturer,
                "family": comp.family,
                "role": comp.role,
                "package": comp.package,
                "footprint": comp.footprint,
                "symbol": comp.symbol,
                "status": "verified" if is_verified_tier(comp.verification_tier) else "ia_extracted",
                "source": source_tag,
            }

    merged = list(by_mpn_low.values())
    if not tokens:
        return merged[:limit]

    return [
        entry
        for entry in merged
        if all(
            tok
            in (
                f"{entry.get('mpn', '')} {entry.get('manufacturer', '')} "
                f"{entry.get('family', '')} {entry.get('role', '')} {entry.get('package', '')}"
            ).lower()
            for tok in tokens
        )
    ][:limit]

