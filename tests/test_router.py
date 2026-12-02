"""Unit tests for the FreeRouting CLI runner."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from prompt2gerber.engines.freerouting.router import FreeRoutingRunner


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
