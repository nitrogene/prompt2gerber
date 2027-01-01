"""Pydantic v2 schemas for prompt2gerber JSON contracts."""

from prompt2gerber.schemas.block_db import (
    BlockComponentTemplate,
    BlockDefinition,
    BlockKeepoutSpec,
    BlockNetTemplate,
    BlockParamSpec,
    BlockPortSpec,
    BlockVariantSpec,
    load_block_db,
    resolve_block,
    search_block_catalog,
)
from prompt2gerber.schemas.component_db import (
    ComponentDefinition,
    ComponentPin,
    DatasheetCitation,
    load_component_db,
)
from prompt2gerber.schemas.constraints import (
    AnchorPlacement,
    BoardConstraints,
    BoardSpec,
    CoordinateFrame,
)
from prompt2gerber.schemas.manifest import (
    ComponentManifestEntry,
    PackageDimensions,
    PcbManifest,
)
from prompt2gerber.schemas.netlist import (
    BlockAnchorSpec,
    BlockInstanceSpec,
    BoardHints,
    ComponentSpec,
    FunctionalBlock,
    MountingHoleHint,
    NetConnection,
    Netlist,
    NetSpec,
    PowerRail,
)

__all__ = [
    "AnchorPlacement",
    "BlockAnchorSpec",
    "BlockComponentTemplate",
    "BlockDefinition",
    "BlockInstanceSpec",
    "BlockKeepoutSpec",
    "BlockNetTemplate",
    "BlockParamSpec",
    "BlockPortSpec",
    "BlockVariantSpec",
    "BoardConstraints",
    "BoardHints",
    "BoardSpec",
    "ComponentDefinition",
    "ComponentManifestEntry",
    "ComponentPin",
    "ComponentSpec",
    "CoordinateFrame",
    "DatasheetCitation",
    "FunctionalBlock",
    "MountingHoleHint",
    "NetConnection",
    "NetSpec",
    "Netlist",
    "PackageDimensions",
    "PcbManifest",
    "PowerRail",
    "load_block_db",
    "load_component_db",
    "resolve_block",
    "search_block_catalog",
]
