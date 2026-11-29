"""Pydantic schema for `manifest.json` (aligned with OBD2 manifest.schema.json)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PackageDimensions(BaseModel):
    """Physical IPC-7351 package dimensions and courtyard margin."""

    model_config = ConfigDict(extra="allow")

    width_mm: float = Field(gt=0)
    length_mm: float = Field(gt=0)
    height_mm: float | None = Field(default=None, gt=0)
    courtyard_margin_mm: float | None = Field(default=None, ge=0)
    description: str | None = None


class ComponentManifestEntry(BaseModel):
    """Component placement metadata and EMC targets."""

    model_config = ConfigDict(extra="allow")

    package: str
    cem_target: dict[str, Any] | None = None
    rigid_group: str | None = None


class PcbManifest(BaseModel):
    """Root `manifest.json` contract consumed by the placement/EMC engine."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_ref: str | None = Field(default=None, alias="$schema")
    project: str
    version: str = "0.1.0"
    date_modified: str | None = None
    description: str | None = None
    schema_semantics: str | None = None
    project_profile: dict[str, Any] = Field(default_factory=dict)
    power_nets: list[str] = Field(default_factory=list)
    packages: dict[str, PackageDimensions] = Field(default_factory=dict)
    placement_constraints: list[dict[str, Any]] = Field(default_factory=list)
    rigid_groups: list[dict[str, Any]] = Field(default_factory=list)
    components: dict[str, ComponentManifestEntry] = Field(default_factory=dict)
