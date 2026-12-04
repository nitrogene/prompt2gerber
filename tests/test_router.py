"""Unit tests for the FreeRouting CLI runner."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from prompt2gerber.engines.freerouting.router import FastRouteRunner, FreeRoutingRunner


def test_freerouting_runner_build_command(tmp_path: Path) -> None:
    """`build_command` assembles the expected headless FreeRouting CLI flags."""
    fake_java = tmp_path / "java.exe"
    fake_jar = tmp_path / "freerouting.jar"
    dsn = tmp_path / "board.dsn"
    ses = tmp_path / "board.ses"

    with patch(
        "prompt2gerber.engines.freerouting.router.ensure_environment",
        return_value=(fake_java, fake_jar),
    ):
        runner = FreeRoutingRunner(dsn_path=dsn, ses_path=ses, max_passes=5, threads=2)

    cmd = runner.build_command()
    assert cmd == [
        str(fake_java),
        "-jar",
        str(fake_jar),
        "-de",
        str(dsn.resolve()),
        "-do",
        str(ses.resolve()),
        "-mp",
        "5",
        "-mt",
        "2",
        "-us",
        "hybrid",
        "-is",
        "prioritized",
        "--gui.enabled=false",
    ]


def test_freerouting_runner_missing_dsn(tmp_path: Path) -> None:
    """`run` raises FileNotFoundError when the source DSN file does not exist."""
    with patch(
        "prompt2gerber.engines.freerouting.router.ensure_environment",
        return_value=(tmp_path / "java.exe", tmp_path / "freerouting.jar"),
    ):
        runner = FreeRoutingRunner(
            dsn_path=tmp_path / "missing.dsn",
            ses_path=tmp_path / "out.ses",
        )

    with pytest.raises(FileNotFoundError):
        runner.run()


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


def test_freerouting_runner_stops_early_on_stagnation(tmp_path: Path) -> None:
    """`FreeRoutingRunner.run` terminates early when passes stagnate and SES exists."""
    dsn = tmp_path / "board.dsn"
    ses = tmp_path / "board.ses"
    dsn.write_text("(pcb board)", encoding="utf-8")
    ses.write_text("(session board)", encoding="utf-8")

    lines = [
        "Auto-routing pass #1 was completed in 0.1 seconds with score 100.0 (2 unrouted and 1 violations)\n",
        "Auto-routing pass #2 was completed in 0.1 seconds with score 100.0 (2 unrouted and 1 violations)\n",
        "Auto-routing pass #3 was completed in 0.1 seconds with score 100.0 (2 unrouted and 1 violations)\n",
        "Auto-routing pass #4 was completed in 0.1 seconds with score 100.0 (2 unrouted and 1 violations)\n",
    ]

    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = iter(lines)
            self.terminated = False

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            pass

        def wait(self, timeout: int | None = None) -> int:
            return 0

    fake_proc = _FakeProc()
    with (
        patch(
            "prompt2gerber.engines.freerouting.router.ensure_environment",
            return_value=(tmp_path / "java.exe", tmp_path / "freerouting.jar"),
        ),
        patch("prompt2gerber.engines.freerouting.router.subprocess.Popen", return_value=fake_proc),
    ):
        runner = FreeRoutingRunner(
            dsn_path=dsn,
            ses_path=ses,
            max_passes=10,
            stagnation_patience=2,
        )
        metrics = runner.run()

    assert fake_proc.terminated is True
    assert metrics["stagnated"] is True
    assert metrics["passes_completed"] == 3
    assert metrics["unrouted_items"] == 2
