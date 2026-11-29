"""Schema and loader for human-reviewed complex component definitions (`data/components/`)."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ComponentPin(BaseModel):
    """Pin definition extracted from a manufacturer datasheet."""

    number: str
    name: str
    type: str = "passive"
    description: str | None = None


class ComponentDefinition(BaseModel):
    """Complex component definition stored as JSON under `data/components/`."""

    model_config = ConfigDict(extra="allow")

    mpn: str
    manufacturer: str
    role: str
    package: str
    footprint: str
    symbol: str | None = None
    datasheet_url: str
    datasheet_revision: str | None = None
    reviewed_by_human: bool = False
    ratings: dict[str, Any] = Field(default_factory=dict)
    pins: list[ComponentPin] = Field(default_factory=list)
    schematic_guidelines: list[str] = Field(default_factory=list)
    pcb_guidelines: list[str] = Field(default_factory=list)


def get_builtin_components_dir() -> Path | None:
    """Locate `data/components/` from repo root or packaged wheel resources."""
    repo_candidate = Path(__file__).resolve().parents[3] / "data" / "components"
    if repo_candidate.is_dir():
        return repo_candidate

    try:
        pkg_candidate = Path(str(importlib.resources.files("prompt2gerber") / "data" / "components"))
        if pkg_candidate.is_dir():
            return pkg_candidate
    except (ModuleNotFoundError, TypeError):
        pass
    return None


def load_component_db(directories: list[Path] | None = None) -> dict[str, ComponentDefinition]:
    """Load component JSON definitions keyed by MPN (later directories override earlier ones)."""
    search_dirs: list[Path] = []
    if directories is not None:
        search_dirs = directories
    else:
        builtin_dir = get_builtin_components_dir()
        if builtin_dir is not None:
            search_dirs.append(builtin_dir)

    catalog: dict[str, ComponentDefinition] = {}
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for json_file in sorted(directory.glob("*.json")):
            data = json.loads(json_file.read_text(encoding="utf-8"))
            comp = ComponentDefinition.model_validate(data)
            catalog[comp.mpn] = comp
    return catalog
