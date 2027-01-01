"""Unit tests for the FastRoute CLI runner."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from prompt2gerber.engines.routing.router import (
    FastRouteRunner,
    parse_fastroute_diagnosis,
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
        "prompt2gerber.engines.routing.router.ensure_fastroute_binary",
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
        "--router.fanout.enabled=false",
    ]


def test_fastroute_runner_missing_dsn(tmp_path: Path) -> None:
    """`FastRouteRunner.run` raises FileNotFoundError when the source DSN file does not exist."""
    with patch(
        "prompt2gerber.engines.routing.router.ensure_fastroute_binary",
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
        "prompt2gerber.engines.routing.router.ensure_fastroute_binary",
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
            fanout_enabled=True,
            optimizer_mode="parallel",
            layer_heights_mm=[0.0, 0.21, 1.39, 1.6],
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
    assert "--router.fanout.enabled=true" in cmd
    assert "--optimizer-mode=parallel" in cmd
    assert "--layer-heights=0,0.21,1.39,1.6" in cmd


def test_parse_fastroute_diagnosis_congestion_and_blocked() -> None:
    """`parse_fastroute_diagnosis` classifies congested vs blocked nets and components."""
    metrics = {
        "diagnosis": {"congestion": 1, "blocked": 1, "ignored": 0},
        "unrouted_details": [
            {
                "net": "SPI_CLK",
                "from": {"kind": "pin", "component": "U1", "pin": "5"},
                "to": {"kind": "pin", "component": "U2", "pin": "1"},
                "diagnosis": {"class": "congestion"},
            },
            {
                "net": "VIN",
                "from": {"kind": "plane"},
                "to": {"kind": "pin", "component": "J1", "pin": "1"},
                "diagnosis": {
                    "class": "blocked",
                    "to_alone": {"state": "Failed", "details": "Clearance violation near edge"},
                },
            },
        ],
    }

    summary = parse_fastroute_diagnosis(metrics)
    assert summary.congestion_count == 1
    assert summary.blocked_count == 1
    assert summary.congested_nets == ["SPI_CLK"]
    assert summary.congested_components == {"U1", "U2"}
    assert summary.blocked_nets == ["VIN"]
    assert summary.blocked_components == {"J1"}
    assert summary.blocked_reasons == ["VIN (J1): Clearance violation near edge"]


def test_compute_adaptive_max_time_sec() -> None:
    """`compute_adaptive_max_time_sec` scales between 300s and 900s with net count and fanout."""
    from prompt2gerber.engines.routing.router import compute_adaptive_max_time_sec

    assert compute_adaptive_max_time_sec(8, fanout_enabled=False) == 300
    assert compute_adaptive_max_time_sec(28, fanout_enabled=True) == 352
    assert compute_adaptive_max_time_sec(150, fanout_enabled=True) == 840
    assert compute_adaptive_max_time_sec(500, fanout_enabled=True) == 1800
    assert compute_adaptive_max_time_sec(58, fanout_enabled=True, layers=6, pads_count=500) == 1012
    assert compute_adaptive_max_time_sec(148, fanout_enabled=True, layers=6, pads_count=680) == 1552


def test_resolve_ignored_gnd_dsn_classes_and_runner_flags(tmp_path: Path) -> None:
    """GND class is skipped on 4+ layer boards only, and `ignore_net_classes` / `neck_width_um` emit flags."""
    from prompt2gerber.engines.routing.router import (
        FastRouteRunner,
        resolve_ignored_gnd_dsn_classes,
    )
    from prompt2gerber.schemas.constraints import BoardConstraints

    dsn = tmp_path / "board.dsn"
    dsn.write_text(
        "(pcb board.dsn\n"
        "  (network\n"
        "    (class kicad_default_GND GND\n"
        "      (rule (width 250) (clearance 150))\n"
        "    )\n"
        "    (class kicad_default_SIG SIG1 SIG2\n"
        "      (rule (width 150) (clearance 127))\n"
        "    )\n"
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    c_2l = BoardConstraints.model_validate(
        {"project": "B2L", "version": "0.1.0", "board": {"width_mm": 40, "height_mm": 30, "layers": 2}, "plane_nets": ["GND"]}
    )
    c_4l = BoardConstraints.model_validate(
        {"project": "B4L", "version": "0.1.0", "board": {"width_mm": 40, "height_mm": 30, "layers": 4}, "plane_nets": ["GND"]}
    )
    assert resolve_ignored_gnd_dsn_classes(dsn, c_2l) == []
    assert resolve_ignored_gnd_dsn_classes(dsn, c_4l) == ["kicad_default_GND"]

    with patch("prompt2gerber.engines.routing.router.ensure_fastroute_binary", return_value=Path("fastroute")):
        runner = FastRouteRunner(
            dsn,
            tmp_path / "board.ses",
            neck_width_um=127,
            ignore_net_classes=["kicad_default_GND"],
        )
        cmd = runner.build_command()
    assert "--router.neck_width_um=127" in cmd
    assert "--router.autorouter.ignore_net_classes=kicad_default_GND" in cmd


def test_fastroute_runner_clears_stale_outputs_and_kills_stalled_stdout(tmp_path: Path) -> None:
    """I4 regression: stale `.ses`/report are unlinked and `timeout_sec` kills a stalled stdout loop."""
    import sys

    dsn = tmp_path / "board.dsn"
    ses = tmp_path / "board.ses"
    rep = tmp_path / "board.fastroute.json"
    dsn.write_text("(pcb board)", encoding="utf-8")
    ses.write_text("(stale ses)", encoding="utf-8")
    rep.write_text('{"stats": {"unrouted": 0, "violations": 0}}', encoding="utf-8")

    # Spawn a Python child that sleeps without closing stdout (never emits EOF)
    with patch(
        "prompt2gerber.engines.routing.router.ensure_fastroute_binary",
        return_value=Path(sys.executable),
    ):
        runner = FastRouteRunner(dsn, ses, timeout_sec=1)
        with patch.object(
            runner,
            "build_command",
            return_value=[sys.executable, "-c", "import time; time.sleep(10)"],
        ):
            metrics = runner.run()

    assert not ses.exists()
    assert not rep.exists()
    assert metrics["timed_out"] is True
    assert metrics["success"] is False
    assert metrics["output_ses_exists"] is False
