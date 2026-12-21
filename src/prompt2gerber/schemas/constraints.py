"""Pydantic schema for `constraints.json` (aligned with OBD2 constraints.schema.json)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class CoordinateFrame(BaseModel):
    """Coordinate system convention for PCB placement."""

    model_config = ConfigDict(extra="allow")

    unit: Literal["mm", "mil"] = "mm"
    origin: str = "top-left"
    y_axis: str | None = None
    rotation: str | None = None
    internal_resolution_mm: float | None = Field(default=None, gt=0)
    final_snap_mm: float | None = Field(default=None, gt=0)


class BoardSpec(BaseModel):
    """Physical board geometry and layer stackup."""

    model_config = ConfigDict(extra="allow")

    width_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)
    layers: int = Field(ge=1)
    outline_polygon_mm: list[list[float]] | None = None
    stackup: dict[str, Any] = Field(default_factory=dict)
    edge_clearance_mm: float | None = Field(default=None, ge=0)
    mounting_holes: list[dict[str, Any]] = Field(default_factory=list)


class AnchorPlacement(BaseModel):
    """Locked component coordinate on the PCB."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    x_mm: float
    y_mm: float
    rot_deg: float = Field(
        default=0.0,
        validation_alias=AliasChoices("rot_deg", "rotation_deg"),
    )
    side: Literal["top", "bottom"] = "top"
    edge_flush: str | None = None

    @field_validator("side", mode="before")
    @classmethod
    def _normalize_side(cls, v: Any) -> Any:
        if isinstance(v, str):
            low = v.strip().lower()
            if low in ("f.cu", "front", "top"):
                return "top"
            if low in ("b.cu", "back", "bottom"):
                return "bottom"
        return v


class DifferentialPairSpec(BaseModel):
    """Differential pair routing and length-matching specification."""

    model_config = ConfigDict(extra="allow")

    p: str
    n: str
    gap_mm: float | None = Field(default=None, gt=0)
    skew_mm: float | None = Field(default=None, ge=0)


class LengthMatchingGroup(BaseModel):
    """Net length-matching group specification for FastRoute `--tune`."""

    model_config = ConfigDict(extra="allow")

    name: str
    nets: list[str]
    tolerance_mm: float = Field(default=0.5, gt=0)
    target_mm: float | None = Field(default=None, gt=0)


class TopCutoutSpec(BaseModel):
    """Rectangular opening in the top enclosure lid (e.g. OLED/TFT display window)."""

    model_config = ConfigDict(extra="allow")

    name: str = "display"
    x_mm: float = Field(ge=0)
    y_mm: float = Field(ge=0)
    width_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)
    bezel_mm: float = Field(default=0.0, ge=0)


class BoardConstraints(BaseModel):
    """Root `constraints.json` contract consumed by Pipeline 2."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_ref: str | None = Field(default=None, alias="$schema")
    project: str
    version: str = "0.1.0"
    pcb_manifest: str | None = None
    schema_semantics: str | None = None
    fabricator_profile: str | None = None
    frame: CoordinateFrame = Field(default_factory=CoordinateFrame)
    board: BoardSpec
    anchors: dict[str, AnchorPlacement] = Field(default_factory=dict)
    keepout_zones: list[dict[str, Any]] = Field(default_factory=list)
    separation_rules: list[dict[str, Any]] = Field(default_factory=list)
    plane_nets: list[str] = Field(default_factory=list)
    net_classes: dict[str, Any] = Field(default_factory=dict)
    differential_pairs: list[DifferentialPairSpec] = Field(default_factory=list)
    length_matching_groups: list[LengthMatchingGroup] = Field(default_factory=list)
    high_speed_nets: list[str] = Field(default_factory=list)
    no_neckdown_classes: list[str] = Field(default_factory=list)
    side_overrides: dict[str, Literal["top", "bottom"]] = Field(default_factory=dict)
    top_cutouts: list[TopCutoutSpec] = Field(default_factory=list)

    @field_validator("side_overrides", mode="before")
    @classmethod
    def _normalize_side_overrides(cls, v: Any) -> Any:
        if not isinstance(v, dict):
            return v
        out: dict[str, str] = {}
        for k, val in v.items():
            if isinstance(val, str):
                low = val.strip().lower()
                if low in ("f.cu", "front", "top"):
                    out[str(k)] = "top"
                    continue
                if low in ("b.cu", "back", "bottom"):
                    out[str(k)] = "bottom"
                    continue
            out[str(k)] = val
        return out


_HIGH_SPEED_NAME_TOKENS = (
    "CLK",
    "OSC",
    "XTAL",
    "SCK",
    "SCLK",
    "BCK",
    "LRCK",
    "RMII",
    "TMDS",
    "USB_D",
    "LVDS",
    "MIPI",
    "QSPI",
)


def collect_high_speed_nets(
    constraints: BoardConstraints,
    candidate_net_names: Iterable[str] = (),
) -> set[str]:
    """Collect explicit high-speed/critical nets from `constraints` plus name-heuristic fallback."""
    hs: set[str] = set(constraints.high_speed_nets)
    for dp in constraints.differential_pairs:
        hs.add(dp.p)
        hs.add(dp.n)
    for grp in constraints.length_matching_groups:
        hs.update(grp.nets)
    for cfg in constraints.net_classes.values():
        if isinstance(cfg, dict) and (cfg.get("high_speed") or cfg.get("critical")):
            for net_name in cfg.get("nets", []) or []:
                hs.add(str(net_name))
    for net_name in candidate_net_names:
        upper = net_name.upper()
        if any(tok in upper for tok in _HIGH_SPEED_NAME_TOKENS):
            hs.add(net_name)
    return hs
