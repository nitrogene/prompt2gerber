"""Tests for hybrid macro-component clustering and hardened decoupling cap snapping."""

from __future__ import annotations

from typing import Any

from prompt2gerber.engines.placer.emc_targets import _EmcTargets
from prompt2gerber.engines.placer.macro_clusters import (
    build_decoupling_clusters,
    compute_cluster_poses,
)
from prompt2gerber.engines.placer.post_passes import _snap_decoupling_caps
from prompt2gerber.schemas import BoardConstraints, BoardSpec


def _make_emc_targets(
    decoupling_groups: list[tuple[str, list[str]]],
    pad_offsets: dict[tuple[str, str, int], tuple[float, float]] | None = None,
    decoupling_pads: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] | None = None,
) -> _EmcTargets:
    return _EmcTargets(
        decoupling_groups=decoupling_groups,
        inductor_pairs=[],
        separation_rules=[],
        pad_offsets=pad_offsets or {},
        net_weights={},
        decoupling_pads=decoupling_pads or {},
    )


def test_build_decoupling_clusters_exclusive_only() -> None:
    targets = _make_emc_targets(
        [
            ("C1", ["U1"]),
            ("C2", ["U1"]),
            ("C_SHARED", ["U1", "U2"]),
            ("C_ANCHORED", ["U1"]),
            ("C3", ["U2"]),
        ]
    )
    state = {
        "U1": (10.0, 10.0, 0.0),
        "U2": (30.0, 10.0, 0.0),
        "C1": (12.0, 10.0, 0.0),
        "C2": (10.0, 12.0, 0.0),
        "C_SHARED": (20.0, 10.0, 0.0),
        "C_ANCHORED": (14.0, 10.0, 0.0),
        "C3": (32.0, 10.0, 0.0),
    }
    movable = {"U1", "U2", "C1", "C2", "C_SHARED", "C3"}

    clusters = build_decoupling_clusters(targets, movable, state)

    assert clusters == {
        "U1": ("C1", "C2"),
        "U2": ("C3",),
    }


def test_build_decoupling_clusters_respects_per_ic_cap() -> None:
    targets = _make_emc_targets([("C1", ["U1"]), ("C2", ["U1"]), ("C3", ["U1"])])
    state = {
        "U1": (10.0, 10.0, 0.0),
        "C1": (11.0, 10.0, 0.0),
        "C2": (12.0, 10.0, 0.0),
        "C3": (13.0, 10.0, 0.0),
    }
    clusters = build_decoupling_clusters(
        targets,
        set(state),
        state,
        max_cluster_caps_per_ic=2,
    )
    assert clusters == {"U1": ("C1", "C2")}


def test_compute_cluster_poses_translates_rotates_and_clamps() -> None:
    state = {
        "U1": (10.0, 10.0, 0.0),
        "C1": (12.0, 10.0, 0.0),  # +2 mm in +X
        "C2": (10.0, 29.0, 90.0),
    }
    # Rotate +90 deg around U1 (KiCad CCW/CW per rotate_vector) and move to (20, 15).
    poses = compute_cluster_poses(
        "U1",
        ("C1", "C2"),
        (20.0, 15.0, 90.0),
        state,
        (1.0, 30.0, 1.0, 30.0),
    )
    by_ref = {r: (x, y, rot) for r, x, y, rot in poses}
    assert by_ref["U1"] == (20.0, 15.0, 90.0)
    assert by_ref["C1"][2] == 90.0
    assert abs(by_ref["C1"][0] - 20.0) < 1e-6
    assert abs(abs(by_ref["C1"][1] - 15.0) - 2.0) < 1e-6
    assert 1.0 <= by_ref["C2"][0] <= 30.0
    assert 1.0 <= by_ref["C2"][1] <= 30.0


class _FakeSnapEvaluator:
    """Minimal evaluator supporting `evaluate_move` and `commit_move` for snap/swap tests."""

    def __init__(
        self,
        *,
        state: dict[str, tuple[float, float, float]],
        layers: dict[str, int],
        **_: object,
    ) -> None:
        self.state = state
        self.layers = layers
        self.total_overlaps = 0
        self.cur_cost = self._cost()

    def _cost(self) -> float:
        # Reward C1 being close to U1 and penalize C1 staying on layer 1 when R1 blocks layer 1 near U1.
        ux, uy, _ = self.state["U1"]
        cx, cy, _ = self.state["C1"]
        dist = ((cx - ux) ** 2 + (cy - uy) ** 2) ** 0.5
        return dist * 10.0

    def evaluate_move(
        self,
        ref: str,
        new_x: float,
        new_y: float,
        new_rot: float,
        new_layer: int,
    ) -> tuple[float, tuple[Any, ...]]:
        old_pose = self.state[ref]
        old_layer = self.layers[ref]
        self.state[ref] = (new_x, new_y, new_rot)
        self.layers[ref] = new_layer
        # Simulate overlap whenever C1 and R1 share the exact same cell on the same layer.
        overlaps = 0
        if (
            "R1" in self.state
            and self.layers["C1"] == self.layers["R1"]
            and abs(self.state["C1"][0] - self.state["R1"][0]) < 0.8
            and abs(self.state["C1"][1] - self.state["R1"][1]) < 0.8
        ):
            overlaps = 1
        cost = self._cost() + overlaps * 1000.0
        self.state[ref] = old_pose
        self.layers[ref] = old_layer
        return cost, (ref, new_x, new_y, new_rot, new_layer, 0, 0, 0, 0, 0, overlaps)

    def commit_move(self, token: tuple[Any, ...]) -> None:
        ref, nx, ny, nrot, nlayer = token[:5]
        self.state[ref] = (nx, ny, nrot)
        self.layers[ref] = nlayer
        self.total_overlaps = (
            1
            if (
                "R1" in self.state
                and self.layers["C1"] == self.layers["R1"]
                and abs(self.state["C1"][0] - self.state["R1"][0]) < 0.8
                and abs(self.state["C1"][1] - self.state["R1"][1]) < 0.8
            )
            else 0
        )
        self.cur_cost = self._cost()


def test_snap_decoupling_caps_uses_bottom_layer_when_eligible() -> None:
    constraints = BoardConstraints(project="TestBoard", board=BoardSpec(width_mm=40.0, height_mm=40.0, layers=4, edge_clearance_mm=0.5))
    state = {
        "U1": (20.0, 20.0, 0.0),
        "C1": (35.0, 35.0, 0.0),
    }
    layers = {"U1": 1, "C1": 1}
    targets = _make_emc_targets([("C1", ["U1"])])

    moved = _snap_decoupling_caps(
        state,
        layers,
        movable_set={"C1"},
        snapshot=None,  # type: ignore[arg-type]
        constraints=constraints,
        manifest=None,
        routing_margin_mm=0.25,
        extents_cache={},
        emc_targets=targets,
        evaluator_cls=_FakeSnapEvaluator,
        bottom_eligible={"C1"},
    )
    assert moved == 1
    ux, uy, _ = state["U1"]
    cx, cy, _ = state["C1"]
    assert ((cx - ux) ** 2 + (cy - uy) ** 2) ** 0.5 <= 3.0


def test_snap_decoupling_caps_swaps_with_blocking_passive() -> None:
    # Make direct evaluator reject all layer-1 poses close to U1 EXCEPT R1's exact slot
    # by placing R1 close to U1 and starting C1 far away; _try_passive_slot_swap moves C1 in.
    constraints = BoardConstraints(project="TestBoard", board=BoardSpec(width_mm=40.0, height_mm=40.0, layers=4, edge_clearance_mm=0.5))
    state = {
        "U1": (20.0, 20.0, 0.0),
        "R1": (21.5, 20.0, 0.0),
        "C1": (35.0, 35.0, 0.0),
    }
    layers = {"U1": 1, "R1": 1, "C1": 1}
    targets = _make_emc_targets([("C1", ["U1"])])

    class _StrictSwapEval(_FakeSnapEvaluator):
        def evaluate_move(
            self,
            ref: str,
            new_x: float,
            new_y: float,
            new_rot: float,
            new_layer: int,
        ) -> tuple[float, tuple[Any, ...]]:
            # Block all non-swap moves for C1 near U1 except R1's exact coordinates.
            if (
                ref == "C1"
                and ((new_x - 20.0) ** 2 + (new_y - 20.0) ** 2) ** 0.5 < 6.0
                and not (abs(new_x - 21.5) < 0.05 and abs(new_y - 20.0) < 0.05)
            ):
                return 99999.0, (ref, new_x, new_y, new_rot, new_layer, 0, 0, 0, 0, 0, 1)
            return super().evaluate_move(ref, new_x, new_y, new_rot, new_layer)

    moved = _snap_decoupling_caps(
        state,
        layers,
        movable_set={"C1", "R1"},
        snapshot=None,  # type: ignore[arg-type]
        constraints=constraints,
        manifest=None,
        routing_margin_mm=0.25,
        extents_cache={},
        emc_targets=targets,
        evaluator_cls=_StrictSwapEval,
        passive_swap_eligible={"R1"},
    )
    assert moved == 1
    assert state["C1"][:2] == (21.5, 20.0)
    assert state["R1"][:2] == (35.0, 35.0)


def test_extract_component_near_map_reads_declared_constraints_field() -> None:
    from prompt2gerber.pipeline2_helpers import extract_component_near_map
    from prompt2gerber.schemas import ComponentSpec, NetConnection, Netlist, NetSpec

    nl = Netlist(
        project="TestBoard",
        components={
            "U_CAN": ComponentSpec(
                symbol="Interface_CAN_LIN:TJA1051T-3",
                footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                value="TJA1051T/3",
                block="canfd",
                role="transceiver",
            ),
            "C_CAN_5V": ComponentSpec(
                symbol="Device:C",
                footprint="Capacitor_SMD:C_0603_1608Metric",
                value="100nF",
                block="canfd",
                role="decoupling",
                constraints={"near": ["U_CAN"]},
            ),
            "C_SINGLE": ComponentSpec(
                symbol="Device:C",
                footprint="Capacitor_SMD:C_0603_1608Metric",
                value="100nF",
                block="canfd",
                role="decoupling",
                constraints={"near": "U_CAN"},
            ),
        },
        nets=[
            NetSpec(
                name="VCC_5V",
                connections=[
                    NetConnection(ref="U_CAN", pin="3"),
                    NetConnection(ref="C_CAN_5V", pin="1"),
                ],
            )
        ],
    )

    assert extract_component_near_map(nl) == {
        "C_CAN_5V": ["U_CAN"],
        "C_SINGLE": ["U_CAN"],
    }
