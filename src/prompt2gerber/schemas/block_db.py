"""Schema and loader for KiCad 10-compatible reference design blocks (`data/blocks/`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from prompt2gerber.schemas.component_db import _get_builtin_data_subdir


class BlockPortSpec(BaseModel):
    """External electrical interface port exposed by a reference block."""

    model_config = ConfigDict(extra="allow")

    name: str
    description: str = ""
    required: bool = True
    direction: Literal["power_in", "power_out", "input", "output", "bidirectional", "passive"] = (
        "passive"
    )
    net_class: str | None = None
    default_net: str | None = None


class BlockParamSpec(BaseModel):
    """Configurable electrical/sizing parameter for a reference block."""

    model_config = ConfigDict(extra="allow")

    name: str
    type: Literal["float", "int", "str", "bool"] = "float"
    default: Any = None
    min: float | None = None
    max: float | None = None
    unit: str | None = None
    description: str = ""


class BlockComponentTemplate(BaseModel):
    """Internal component definition inside a reference block."""

    model_config = ConfigDict(extra="allow")

    local_ref: str
    symbol: str
    footprint: str
    value: str
    mpn: str | None = None
    lcsc: str | None = None
    jlcpcb_type: Literal["Basic Part", "Extended Part", "Standard"] | None = None
    package: str | None = None
    role: str = ""
    description: str | None = None


class BlockNetConnectionTemplate(BaseModel):
    """Pin endpoint referencing a block-local component reference."""

    ref: str
    pin: str


class BlockNetTemplate(BaseModel):
    """Internal or port-bound electrical net inside a reference block."""

    model_config = ConfigDict(extra="allow")

    name: str
    connections: list[BlockNetConnectionTemplate] = Field(min_length=1)
    net_class: str | None = None
    port: str | None = None


class BlockKeepoutSpec(BaseModel):
    """Keepout rectangle in block-local coordinates targeting a symbolic layer role."""

    model_config = ConfigDict(extra="allow")

    layer_role: str = "REF_GND"
    x_min_mm: float
    y_min_mm: float
    x_max_mm: float
    y_max_mm: float
    no_tracks: bool = True
    no_vias: bool = False
    no_pour: bool = False
    description: str = ""


class BlockVariantSpec(BaseModel):
    """Pre-routed PCB layout variant (e.g. `default` 2L+, `4l` compact/thermal)."""

    model_config = ConfigDict(extra="allow")

    pcb_file: str = "default.kicad_pcb"
    min_layers: int = Field(default=2, ge=1)
    preferred_layers: list[int] = Field(default_factory=list)
    layer_roles: dict[str, str] = Field(
        default_factory=lambda: {"F.Cu": "TOP_SIG", "B.Cu": "BOT_SIG"}
    )
    require_adjacent_gnd: bool = False
    impedance_controlled: bool = False
    allow_bottom_flip: bool = True
    description: str = ""


class BlockDefinition(BaseModel):
    """Reference circuit block stored in KiCad 10 `.kicad_blocks/<name>.kicad_block/block.json`."""

    model_config = ConfigDict(extra="allow")

    id: str
    family: str
    name: str
    description: str
    keywords: list[str] = Field(default_factory=list)
    fields: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    kb_rules: list[str] = Field(default_factory=list)
    reviewed_by_human: bool = False
    calculator: str | None = None
    ports: list[BlockPortSpec] = Field(default_factory=list)
    params: list[BlockParamSpec] = Field(default_factory=list)
    components: list[BlockComponentTemplate] = Field(default_factory=list)
    nets: list[BlockNetTemplate] = Field(default_factory=list)
    net_classes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    separation_rules: list[dict[str, Any]] = Field(default_factory=list)
    keepouts: list[BlockKeepoutSpec] = Field(default_factory=list)
    variants: dict[str, BlockVariantSpec] = Field(default_factory=dict)
    bbox_mm: tuple[float, float] | None = None
    block_dir: Path | None = Field(default=None, exclude=True)

    @property
    def min_layers(self) -> int:
        """Minimum board layer count across all declared layout variants."""
        if not self.variants:
            return 2
        return min(v.min_layers for v in self.variants.values())


def get_builtin_blocks_dir() -> Path | None:
    """Locate `data/blocks/` from repo root or packaged wheel resources."""
    return _get_builtin_data_subdir("blocks")


def _iter_block_json_files(root: Path) -> list[Path]:
    """Return sorted `block.json` files inside KiCad 10 `.kicad_block` directories."""
    if not root.is_dir():
        return []
    found: list[Path] = []
    for candidate in sorted(root.rglob("block.json")):
        if candidate.parent.name.endswith(".kicad_block"):
            found.append(candidate)
    return found


def load_block_db(
    blocks_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, BlockDefinition]:
    """Load built-in `data/blocks/` and optional workspace `libs/blocks/` overrides."""
    db: dict[str, BlockDefinition] = {}

    builtin_dir = blocks_dir or get_builtin_blocks_dir()
    search_dirs: list[Path] = []
    if builtin_dir is not None and builtin_dir.is_dir():
        search_dirs.append(builtin_dir)
    if workspace_dir is not None:
        local_dir = Path(workspace_dir) / "libs" / "blocks"
        if local_dir.is_dir():
            search_dirs.append(local_dir)

    for directory in search_dirs:
        for json_path in _iter_block_json_files(directory):
            try:
                raw = json.loads(json_path.read_text(encoding="utf-8"))
                block = BlockDefinition.model_validate(raw)
            except (OSError, ValueError):
                continue
            block.block_dir = json_path.parent
            db[block.id] = block

    return db


def resolve_block(
    block_id: str,
    block_db: dict[str, BlockDefinition] | None = None,
    workspace_dir: Path | None = None,
) -> BlockDefinition | None:
    """Resolve a block by exact id (`power/tps54331_buck`) or unique short name (`tps54331_buck`)."""
    db = block_db if block_db is not None else load_block_db(workspace_dir=workspace_dir)
    key = block_id.strip()
    if key in db:
        return db[key]
    lowered = key.lower()
    for bid, block in db.items():
        if bid.lower() == lowered or block.name.lower() == lowered:
            return block
    return None


def search_block_catalog(
    query: str = "",
    family: str | None = None,
    max_layers: int | None = None,
    workspace_dir: Path | None = None,
    blocks_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Search reference blocks by keyword, family, or layer budget."""
    db = load_block_db(blocks_dir=blocks_dir, workspace_dir=workspace_dir)
    tokens = [tok for tok in query.lower().split() if tok]
    fam_filter = family.strip().lower() if family else None

    results: list[dict[str, Any]] = []
    for block in sorted(db.values(), key=lambda b: b.id):
        if fam_filter and block.family.lower() != fam_filter:
            continue
        if max_layers is not None and block.min_layers > max_layers:
            continue

        haystack = " ".join(
            [
                block.id,
                block.name,
                block.family,
                block.description,
                " ".join(block.keywords),
                " ".join(p.name for p in block.ports),
                " ".join(c.mpn or c.value for c in block.components),
                " ".join(block.kb_rules),
            ]
        ).lower()
        if tokens and not all(tok in haystack for tok in tokens):
            continue

        results.append(
            {
                "id": block.id,
                "family": block.family,
                "name": block.name,
                "description": block.description,
                "keywords": block.keywords,
                "min_layers": block.min_layers,
                "variants": sorted(block.variants.keys()),
                "ports": [p.name for p in block.ports],
                "params": [
                    {
                        "name": p.name,
                        "default": p.default,
                        "min": p.min,
                        "max": p.max,
                        "unit": p.unit,
                    }
                    for p in block.params
                ],
                "bbox_mm": list(block.bbox_mm) if block.bbox_mm else None,
                "kb_rules": block.kb_rules,
                "reviewed_by_human": block.reviewed_by_human,
            }
        )
    return results


def build_block_catalog_index(blocks_dir: Path) -> dict[str, Any]:
    """Generate a lightweight `data/blocks/catalog.json` index from `.kicad_block` folders."""
    entries = search_block_catalog(blocks_dir=blocks_dir)
    return {
        "schema_version": 1,
        "count": len(entries),
        "blocks": entries,
    }
