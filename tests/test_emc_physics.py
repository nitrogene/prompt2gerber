"""Unit tests for EMC physics calculations (ported from OBD2 test_loop_physics.py)."""

from __future__ import annotations

import pytest

from prompt2gerber.engines.placer.emc_physics import (
    decoupling_effective_inductance_nh,
    electric_field_coupling,
    estimate_loop_inductance_nh,
    in_line_path_metrics,
    loop_perimeter,
    magnetic_field_coupling,
    polygon_area_shoelace,
)


def test_shoelace_triangle_and_rectangle() -> None:
    """Shoelace computes exact area and perimeter for simple polygons."""
    assert polygon_area_shoelace([(0.0, 0.0), (4.0, 0.0), (0.0, 3.0)]) == pytest.approx(6.0)
    rect = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
    assert polygon_area_shoelace(rect) == pytest.approx(50.0)
    assert loop_perimeter(rect) == pytest.approx(30.0)


def test_shoelace_collinear_and_orientation_invariance() -> None:
    """Degenerate collinear points yield 0 area; CW and CCW orientations match."""
    assert polygon_area_shoelace([(0.0, 0.0), (5.0, 5.0), (10.0, 10.0)]) == pytest.approx(0.0)
    ccw = [(0.0, 0.0), (4.0, 0.0), (4.0, 3.0), (0.0, 3.0)]
    cw = list(reversed(ccw))
    assert polygon_area_shoelace(ccw) == pytest.approx(polygon_area_shoelace(cw))


def test_loop_inductance_scaling() -> None:
    """Larger loop areas yield higher estimated inductance."""
    compact = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
    large = [(0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0)]
    l_compact = estimate_loop_inductance_nh(compact)
    l_large = estimate_loop_inductance_nh(large)
    assert 2.0 < l_compact < 25.0
    assert l_large > l_compact


def test_magnetic_and_electric_field_decay() -> None:
    """Magnetic coupling decays as 1/r^3 with orthogonality; electric coupling as 1/r^2."""
    c_near = magnetic_field_coupling(dist_mm=2.0)
    c_far = magnetic_field_coupling(dist_mm=10.0)
    assert c_near / c_far > 50.0

    c_parallel = magnetic_field_coupling(dist_mm=5.0, orientation_deg_1=0.0, orientation_deg_2=0.0)
    c_ortho = magnetic_field_coupling(dist_mm=5.0, orientation_deg_1=0.0, orientation_deg_2=90.0)
    assert c_ortho < c_parallel * 0.3

    assert electric_field_coupling(dist_mm=1.0) == pytest.approx(1.0)
    assert electric_field_coupling(dist_mm=2.0) == pytest.approx(0.25)


def test_decoupling_and_inline_metrics() -> None:
    """Decoupling inductance scales with distance and in-line path detects stubs."""
    l_1 = decoupling_effective_inductance_nh(dist_mm=1.0, via_count=2)
    l_5 = decoupling_effective_inductance_nh(dist_mm=5.0, via_count=2)
    assert l_5 - l_1 == pytest.approx(3.2, abs=0.01)

    ordered, detour, violation = in_line_path_metrics((0.0, 0.0), (2.0, 0.0), (10.0, 0.0))
    assert ordered is True
    assert detour == pytest.approx(0.0)
    assert violation == pytest.approx(0.0)
