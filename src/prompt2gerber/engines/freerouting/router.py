"""Headless FreeRouting CLI runner and progress/metrics parser."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from prompt2gerber.engines.freerouting.fastroute_manager import ensure_fastroute_binary
from prompt2gerber.engines.freerouting.jre_manager import ensure_environment

logger = logging.getLogger("prompt2gerber.freerouting.router")

_RE_PASS = re.compile(
    r"Auto-routing pass #(\d+) .* completed in ([\d.]+) seconds with score ([\d.]+) "
    r"\((\d+) unrouted and (\d+) violations\)",
    re.IGNORECASE,
)
_RE_STAGE = re.compile(
    r"Auto-routing stage completed: .* final score: ([\d.]+) \((\d+) unrouted and (\d+) violations\)",
    re.IGNORECASE,
)
_RE_OPT = re.compile(
    r"Optimization was completed in ([\d.]+) seconds with the score of ([\d.]+) "
    r"\((\d+) unrouted and (\d+) violations\)",
    re.IGNORECASE,
)


class FreeRoutingRunner:
    """Drive FreeRouting CLI in headless mode and parse routing metrics."""

    def __init__(
        self,
        dsn_path: Path,
        ses_path: Path,
        max_passes: int = 10,
        threads: int = 1,
        updating_strategy: str = "hybrid",
        selection_strategy: str = "prioritized",
        timeout_sec: int = 600,
        stagnation_patience: int = 3,
        runtime_dir: Path | None = None,
    ) -> None:
        self.dsn_path = Path(dsn_path).resolve()
        self.ses_path = Path(ses_path).resolve()
        self.max_passes = max_passes
        self.threads = threads
        self.updating_strategy = updating_strategy
        self.selection_strategy = selection_strategy
        self.timeout_sec = timeout_sec
        self.stagnation_patience = stagnation_patience
        self.java_bin, self.jar_bin = ensure_environment(runtime_dir=runtime_dir)

    def build_command(self) -> list[str]:
        """Build the headless FreeRouting CLI command line.

        Ref: https://github.com/freerouting/freerouting/blob/master/docs/command_line_arguments.md
        """
        return [
            str(self.java_bin),
            "-jar",
            str(self.jar_bin),
            "-de",
            str(self.dsn_path),
            "-do",
            str(self.ses_path),
            "-mp",
            str(self.max_passes),
            "-mt",
            str(self.threads),
            "-us",
            self.updating_strategy,
            "-is",
            self.selection_strategy,
            "--gui.enabled=false",
        ]

    def run(self, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Execute FreeRouting and stream-parse progress metrics."""
        if not self.dsn_path.exists():
            raise FileNotFoundError(f"Source DSN file not found: {self.dsn_path}")

        cmd = self.build_command()
        logger.info(
            "Starting FreeRouting (passes=%d, threads=%d, mode=%s)...",
            self.max_passes,
            self.threads,
            self.updating_strategy,
        )

        start_time = time.time()
        metrics: dict[str, Any] = {
            "success": False,
            "duration_sec": 0.0,
            "unrouted_items": None,
            "violations": None,
            "score": None,
            "passes_completed": 0,
            "stagnated": False,
            "stagnant_passes": 0,
            "output_ses_exists": False,
            "output_ses_size_bytes": 0,
            "summary": "",
        }

        best_state: tuple[int, int, float] | None = None
        stagnant_passes = 0
        early_stopped = False

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line_str = line.strip()
                if not line_str:
                    continue

                if m_pass := _RE_PASS.search(line_str):
                    p_num = int(m_pass.group(1))
                    score = float(m_pass.group(3))
                    unrouted = int(m_pass.group(4))
                    viols = int(m_pass.group(5))
                    metrics["passes_completed"] = max(metrics["passes_completed"], p_num)
                    metrics["unrouted_items"] = unrouted
                    metrics["violations"] = viols
                    metrics["score"] = score
                    if on_progress is not None:
                        on_progress(
                            f"      [Routing] Pass {p_num}/{self.max_passes}: "
                            f"unrouted={unrouted}, violations={viols}, score={score:.1f}"
                        )
                    cur_state = (unrouted, viols, round(score, 3))
                    if best_state is None or cur_state < best_state:
                        best_state = cur_state
                        stagnant_passes = 0
                    else:
                        stagnant_passes += 1
                    metrics["stagnant_passes"] = stagnant_passes
                    if (
                        self.stagnation_patience > 0
                        and stagnant_passes >= self.stagnation_patience
                        and p_num < self.max_passes
                    ):
                        metrics["stagnated"] = True
                        if self.ses_path.exists():
                            logger.info(
                                "FreeRouting stagnated for %d consecutive passes; stopping early.",
                                stagnant_passes,
                            )
                            if on_progress is not None:
                                on_progress(
                                    f"      [Routing] Stagnated for {stagnant_passes} passes; "
                                    "stopping early."
                                )
                            early_stopped = True
                            proc.terminate()
                            break
                    continue

                if m_stage := _RE_STAGE.search(line_str):
                    metrics["score"] = float(m_stage.group(1))
                    metrics["unrouted_items"] = int(m_stage.group(2))
                    metrics["violations"] = int(m_stage.group(3))
                    continue

                if m_opt := _RE_OPT.search(line_str):
                    metrics["score"] = float(m_opt.group(2))
                    metrics["unrouted_items"] = int(m_opt.group(3))
                    metrics["violations"] = int(m_opt.group(4))
                    continue

                if "WARN" in line_str:
                    logger.warning("[FreeRouting] %s", line_str)
                elif "ERROR" in line_str or "Exception" in line_str:
                    logger.error("[FreeRouting] %s", line_str)

            proc.wait(timeout=self.timeout_sec)
        except subprocess.TimeoutExpired:
            if early_stopped:
                proc.kill()
                proc.wait()
            else:
                logger.error("FreeRouting timed out after %ds; terminating.", self.timeout_sec)
                proc.kill()
                proc.wait()

        duration = round(time.time() - start_time, 2)
        metrics["duration_sec"] = duration

        if self.ses_path.exists():
            metrics["output_ses_exists"] = True
            metrics["output_ses_size_bytes"] = self.ses_path.stat().st_size
            if metrics["unrouted_items"] == 0 and metrics["violations"] == 0:
                metrics["success"] = True
                metrics["summary"] = (
                    f"100% routed with 0 violations ({metrics['passes_completed']} passes, {duration:.1f}s)"
                )
            else:
                metrics["summary"] = (
                    f"Partial routing: {metrics['unrouted_items']} unrouted, "
                    f"{metrics['violations']} violations ({duration:.1f}s)"
                )
        else:
            metrics["summary"] = f"Failed: SES file was not generated ({duration:.1f}s)"

        return metrics


_RE_FR_PASS = re.compile(
    r"Auto-routing pass #(\d+)\s+was completed.*?score\s+([0-9.]+)\s*\((\d+)\s+unrouted\s+and\s+(\d+)\s+violations",
    re.IGNORECASE,
)


class FastRouteRunner:
    """Execute FastRoute (Rust port of FreeRouting) and parse its JSON report."""

    def __init__(
        self,
        dsn_path: Path,
        ses_path: Path,
        max_passes: int = 10,
        min_trace_width_um: int = 200,
        timeout_sec: int = 600,
        runtime_dir: Path | None = None,
    ) -> None:
        self.dsn_path = Path(dsn_path).resolve()
        self.ses_path = Path(ses_path).resolve()
        self.report_path = self.ses_path.with_suffix(".fastroute.json")
        self.max_passes = max_passes
        self.min_trace_width_um = min_trace_width_um
        self.timeout_sec = timeout_sec
        self.exe_bin = ensure_fastroute_binary(runtime_dir=runtime_dir)

    def build_command(self) -> list[str]:
        """Build the FastRoute CLI command line."""
        return [
            str(self.exe_bin),
            "-de",
            str(self.dsn_path),
            "-do",
            str(self.ses_path),
            "-mp",
            str(self.max_passes),
            f"--router.min_trace_width_um={self.min_trace_width_um}",
            "--router.copper_to_edge_clearance_um=500",
            f"--report={self.report_path}",
        ]

    def run(self, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Execute FastRoute and return routing metrics compatible with `FreeRoutingRunner`."""
        if not self.dsn_path.exists():
            raise FileNotFoundError(f"Source DSN file not found: {self.dsn_path}")

        cmd = self.build_command()
        start_time = time.time()
        metrics: dict[str, Any] = {
            "success": False,
            "duration_sec": 0.0,
            "unrouted_items": None,
            "violations": None,
            "score": None,
            "passes_completed": 0,
            "output_ses_exists": False,
            "output_ses_size_bytes": 0,
            "summary": "",
        }

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line_str = line.strip()
                if not line_str:
                    continue
                if m_pass := _RE_FR_PASS.search(line_str):
                    p_num = int(m_pass.group(1))
                    score = float(m_pass.group(2))
                    unrouted = int(m_pass.group(3))
                    viols = int(m_pass.group(4))
                    metrics["passes_completed"] = max(metrics["passes_completed"], p_num)
                    metrics["unrouted_items"] = unrouted
                    metrics["violations"] = viols
                    metrics["score"] = score
                    if on_progress is not None:
                        on_progress(
                            f"      [Routing] Pass {p_num}/{self.max_passes}: "
                            f"unrouted={unrouted}, violations={viols}, score={score:.1f}"
                        )
            proc.wait(timeout=self.timeout_sec)
        except subprocess.TimeoutExpired:
            logger.error("FastRoute timed out after %ds; terminating.", self.timeout_sec)
            proc.kill()
            proc.wait()

        duration = round(time.time() - start_time, 2)
        metrics["duration_sec"] = duration

        if self.report_path.is_file():
            try:
                rep = json.loads(self.report_path.read_text(encoding="utf-8"))
                stats = rep.get("stats", {})
                unrouted = int(stats.get("unrouted", metrics["unrouted_items"] or 0))
                total_v = int(stats.get("violations", 0))
                unfixable_v = int(stats.get("violations_unfixable", 0))
                fixable_v = max(0, total_v - unfixable_v)
                metrics["unrouted_items"] = unrouted
                metrics["violations"] = fixable_v
                metrics["violations_unfixable"] = unfixable_v
                metrics["score"] = stats.get("router_score", metrics["score"])
            except (OSError, ValueError, TypeError):
                pass

        if self.ses_path.exists():
            metrics["output_ses_exists"] = True
            metrics["output_ses_size_bytes"] = self.ses_path.stat().st_size
            if metrics["unrouted_items"] == 0 and metrics["violations"] == 0:
                metrics["success"] = True
                metrics["summary"] = (
                    f"100% routed with 0 fixable violations "
                    f"({metrics['passes_completed']} passes, {duration:.1f}s)"
                )
            else:
                metrics["summary"] = (
                    f"Partial routing: {metrics['unrouted_items']} unrouted, "
                    f"{metrics['violations']} violations ({duration:.1f}s)"
                )
        else:
            metrics["summary"] = f"Failed: SES file was not generated ({duration:.1f}s)"

        return metrics
