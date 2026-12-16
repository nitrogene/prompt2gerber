"""Pure placement and EMC physics engines."""

from prompt2gerber.engines.placer.annealer import (
    PlacementResult,
    place_board,
    place_board_portfolio,
)
from prompt2gerber.engines.placer.geometry import (
    BoardGeometrySnapshot,
    ComponentGeometry,
    PadGeometry,
    rotate_vector,
)

__all__ = [
    "BoardGeometrySnapshot",
    "ComponentGeometry",
    "PadGeometry",
    "PlacementResult",
    "place_board",
    "place_board_portfolio",
    "rotate_vector",
]
