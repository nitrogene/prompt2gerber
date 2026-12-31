"""Pydantic schema for `netlist.json` (LLM output combining BOM, semantics, nets, and board hints)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


class PowerRail(BaseModel):
    """Electrical power rail specification (aligned with OBD2 semantics.schema.json)."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    nominal_v: float
    type: str
    max_v: float | None = None
    clamped_v: float | None = None
    max_ripple_mv: float | None = None
    max_current_a: float | None = Field(
        default=None,
        gt=0,
        validation_alias=AliasChoices("max_current_a", "current_a", "imax_a"),
    )
    source: str | None = None
    noise_sensitive: bool = False


class FunctionalBlock(BaseModel):
    """Logical grouping of components in the schematic."""

    model_config = ConfigDict(extra="allow")

    title: str
    description: str
    components: list[str] = Field(default_factory=list)


class ComponentSpec(BaseModel):
    """Component entry combining BOM fields, KiCad symbol/footprint, and semantic role."""

    model_config = ConfigDict(extra="allow")

    symbol: str = Field(..., description="KiCad symbol identifier (e.g., 'Device:R' or custom DB id).")
    footprint: str = Field(..., description="KiCad footprint identifier (e.g., 'Resistor_SMD:R_0603_1608Metric').")
    value: str | None = None
    mpn: str | None = None
    supplier: str | None = None
    supplier_sku: str | None = None
    lifecycle: Literal["active", "nrnd", "obsolete", "unknown"] | None = None
    lcsc: str | None = None
    jlcpcb_type: Literal["Basic Part", "Extended Part", "Standard"] | None = None
    package: str | None = None
    block: str
    role: str
    description: str | None = None
    substitutability: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    mechanical: dict[str, Any] = Field(default_factory=dict)


class NetConnection(BaseModel):
    """Pin-level connection endpoint (`ref` designator + `pin` name or number)."""

    ref: str
    pin: str


class NetSpec(BaseModel):
    """Electrical net connecting two or more component pins."""

    name: str
    connections: list[NetConnection] = Field(min_length=1)
    net_class: str | None = None


class MountingHoleHint(BaseModel):
    """Optional mounting hole suggestion emitted by the LLM."""

    x_mm: float | None = None
    y_mm: float | None = None
    diameter_mm: float = Field(default=2.2, gt=0)
    placement: str | None = Field(default=None, description="Hint such as 'corners' or 'top-edge'.")


class BoardHints(BaseModel):
    """Optional mechanical/layout hints suggested by the LLM for `constraints.json`."""

    width_mm: float | None = Field(default=None, gt=0)
    height_mm: float | None = Field(default=None, gt=0)
    layers: int = Field(default=2, ge=1)
    mounting_holes: list[MountingHoleHint] = Field(default_factory=list)
    edge_preferences: dict[str, str] = Field(
        default_factory=dict,
        description="Preferred board edge per designator (e.g., {'J1': 'left'}).",
    )


class BlockAnchorSpec(BaseModel):
    """Optional fixed board pose for a reference block instance."""

    x_mm: float
    y_mm: float
    rot_deg: float = 0.0


class BlockInstanceSpec(BaseModel):
    """Declarative instantiation of a pre-placed/pre-routed reference block."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, description="Unique instance identifier / designator prefix.")
    block: str = Field(..., min_length=1, description="Block identifier (e.g. 'power/tps54331_buck').")
    params: dict[str, Any] = Field(default_factory=dict)
    ports: dict[str, str] = Field(default_factory=dict)
    side: Literal["top", "bottom"] = "top"
    anchor: BlockAnchorSpec | None = None
    variant: str | None = None
    component_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Netlist(BaseModel):
    """Root `netlist.json` contract produced by the LLM and consumed by Pipeline 1."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    schema_ref: str | None = Field(default=None, alias="$schema")
    project: str
    version: str = "0.1.0"
    description: str | None = None
    power_rails: dict[str, PowerRail] = Field(default_factory=dict)
    functional_blocks: dict[str, FunctionalBlock] = Field(default_factory=dict)
    blocks: list[BlockInstanceSpec] = Field(default_factory=list)
    components: dict[str, ComponentSpec] = Field(default_factory=dict)
    nets: list[NetSpec] = Field(default_factory=list)
    board_hints: BoardHints | None = None

    @model_validator(mode="after")
    def _validate_references(self) -> Netlist:
        if not self.blocks:
            if not self.components:
                raise ValueError("Netlist must define at least one component or reference block.")
            if not self.nets:
                raise ValueError("Netlist must define at least one net or reference block.")

        seen_block_ids: set[str] = set()
        for blk in self.blocks:
            if blk.id in seen_block_ids:
                raise ValueError(f"Duplicate reference block instance id '{blk.id}'.")
            seen_block_ids.add(blk.id)

        known_refs = set(self.components.keys())

        for net in self.nets:
            for conn in net.connections:
                if conn.ref not in known_refs:
                    raise ValueError(
                        f"Net '{net.name}' references unknown component '{conn.ref}'."
                    )

        for block_id, block in self.functional_blocks.items():
            for ref in block.components:
                if ref not in known_refs:
                    raise ValueError(
                        f"Functional block '{block_id}' references unknown component '{ref}'."
                    )

        for ref, comp in self.components.items():
            if self.functional_blocks and comp.block not in self.functional_blocks:
                raise ValueError(
                    f"Component '{ref}' references unknown functional block '{comp.block}'."
                )

        if self.board_hints:
            for ref in self.board_hints.edge_preferences:
                if ref not in known_refs:
                    raise ValueError(
                        f"Board edge preference references unknown component '{ref}'."
                    )

        return self
