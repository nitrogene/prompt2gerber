"""Unit tests for the FastRoute CLI runner."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from prompt2gerber.engines.freerouting.router import (
    FastRouteRunner,
    resolve_fastroute_limits,
    write_pairs_file,
    write_tune_file,
)
from prompt2gerber.schemas import BoardConstraints


def test_fastroute_runner_build_command(tmp_path: Path) -> None:
    """`FastRouteRunner.build_command` assembles the expected Rust CLI flags."""
    fake_exe = tmp_path / "fastroute.exe"
    dsn = tmp_path / "board.dsn"
    ses = tmp_path / "board.ses"

    with patch(
        "prompt2gerber.engines.freerouting.router.ensure_fastroute_binary",
        return_value=fake_exe,
    ):
        runner = FastRouteRunner(dsn_path=dsn, ses_path=ses, max_passes=8, min_trace_width_um=200)

    cmd = runner.build_command()
    assert cmd == [
        str(fake_exe),
        "-de",
        str(dsn.resolve()),
        "-do",
        str(ses.resolve()),
        "-mp",
        "8",
        "--router.min_trace_width_um=200",
        "--router.copper_to_edge_clearance_um=500",
        f"--report={ses.resolve().with_suffix('.fastroute.json')}",
    ]


def test_fastroute_runner_missing_dsn(tmp_path: Path) -> None:
    """`FastRouteRunner.run` raises FileNotFoundError when the source DSN file does not exist."""
    with patch(
        "prompt2gerber.engines.freerouting.router.ensure_fastroute_binary",
        return_value=tmp_path / "fastroute.exe",
    ):
        runner = FastRouteRunner(
            dsn_path=tmp_path / "missing.dsn",
            ses_path=tmp_path / "out.ses",
        )

    with pytest.raises(FileNotFoundError):
        runner.run()


def test_fastroute_constraints_helpers_and_advanced_flags(tmp_path: Path) -> None:
    """`FastRouteRunner` generates `.pairs`/`.tune` files and passes fab limits + flags."""
    constraints = BoardConstraints.model_validate(
        {
            "project": "DiffDemo",
            "fabricator_profile": "jlcpcb",
            "board": {"width_mm": 40.0, "height_mm": 30.0, "layers": 4, "edge_clearance_mm": 0.4},
            "differential_pairs": [{"p": "USB_DP", "n": "USB_DN", "gap_mm": 0.15, "skew_mm": 0.05}],
            "length_matching_groups": [
                {"name": "spi_bus", "nets": ["SPI_CLK", "SPI_MOSI"], "tolerance_mm": 0.3, "target_mm": 25.0}
            ],
            "no_neckdown_classes": ["USB_DIFF"],
        }
    )

    min_tw_um, edge_cl_um = resolve_fastroute_limits(constraints)
    assert min_tw_um == 127
    assert edge_cl_um == 400

    pairs_file = write_pairs_file(constraints, tmp_path / "demo.pairs")
    tune_file = write_tune_file(constraints, tmp_path / "demo.tune")
    assert pairs_file is not None and "pair USB_DP USB_DN gap=0.15 skew=0.05" in pairs_file.read_text()
    assert tune_file is not None and "group spi_bus tolerance=0.3 target=25" in tune_file.read_text()

    fake_exe = tmp_path / "fastroute.exe"
    dsn = tmp_path / "board.dsn"
    ses = tmp_path / "board.ses"
    with patch(
        "prompt2gerber.engines.freerouting.router.ensure_fastroute_binary",
        return_value=fake_exe,
    ):
        runner = FastRouteRunner(
            dsn_path=dsn,
            ses_path=ses,
            max_passes=10,
            min_trace_width_um=min_tw_um,
            copper_to_edge_clearance_um=edge_cl_um,
            pairs_file=pairs_file,
            tune_file=tune_file,
            no_neckdown_classes=constraints.no_neckdown_classes,
            diagnose=True,
            multi_start=4,
            max_time_sec=60,
            max_bend_angle=45,
        )

    cmd = runner.build_command()
    assert f"--router.min_trace_width_um={min_tw_um}" in cmd
    assert f"--router.copper_to_edge_clearance_um={edge_cl_um}" in cmd
    assert f"--pairs={pairs_file}" in cmd
    assert f"--tune={tune_file}" in cmd
    assert "--no-neckdown-classes=USB_DIFF" in cmd
    assert "--diagnose" in cmd
    assert "--multi-start=4" in cmd
    assert "--max-time=60" in cmd
    assert "--router.max_bend_angle=45" in cmd
