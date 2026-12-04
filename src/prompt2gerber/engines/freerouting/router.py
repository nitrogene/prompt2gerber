"""Headless FastRoute CLI runner, constraint file generators, and report parser."""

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
from prompt2gerber.fabricators import get_fabricator_profile
from prompt2gerber.schemas.constraints import BoardConstraints

logger = logging.getLogger("prompt2gerber.freerouting.router")

_RE_FR_PASS = re.compile(
    r"Auto-routing pass #(\d+)\s+was completed.*?score\s+([0-9.]+)\s*\((\d+)\s+unrouted\s+and\s+(\d+)\s+violations",
    re.IGNORECASE,
)


def resolve_fastroute_limits(constraints: BoardConstraints) -> tuple[int, int]:
    """Return `(min_trace_width_um, copper_to_edge_clearance_um)` from `constraints`."""
    edge_mm = constraints.board.edge_clearance_mm if constraints.board.edge_clearance_mm is not None else 0.5
    if constraints.fabricator_profile:
        profile = get_fabricator_profile(constraints.fabricator_profile)
        min_tw_mm = profile.min_track_width_mm
        edge_mm = max(edge_mm, profile.min_edge_clearance_mm)
    else:
        min_tw_mm = 0.20

    return max(50, round(min_tw_mm * 1000)), max(100, round(edge_mm * 1000))


def write_pairs_file(constraints: BoardConstraints, out_path: Path) -> Path | None:
    """Write a FastRoute `--pairs` file from `constraints.differential_pairs`, or return `None`."""
    if not constraints.differential_pairs:
        return None
    lines: list[str] = []
    for pair in constraints.differential_pairs:
        parts = [f"pair {pair.p} {pair.n}"]
        if pair.gap_mm is not None:
            parts.append(f"gap={pair.gap_mm:g}")
        if pair.skew_mm is not None:
            parts.append(f"skew={pair.skew_mm:g}")
        lines.append(" ".join(parts))

    target = Path(out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def write_tune_file(constraints: BoardConstraints, out_path: Path) -> Path | None:
    """Write a FastRoute `--tune` file from `constraints.length_matching_groups`, or return `None`."""
    if not constraints.length_matching_groups:
        return None
    lines: list[str] = []
    for grp in constraints.length_matching_groups:
        header = f"group {grp.name} tolerance={grp.tolerance_mm:g}"
        if grp.target_mm is not None:
            header += f" target={grp.target_mm:g}"
        lines.append(header)
        for net_name in grp.nets:
            lines.append(f"  {net_name}")

    target = Path(out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


class FastRouteRunner:
    """Execute FastRoute (Rust port of FreeRouting) and parse its JSON report."""

    def __init__(
        self,
        dsn_path: Path,
        ses_path: Path,
        max_passes: int = 10,
        min_trace_width_um: int = 200,
        copper_to_edge_clearance_um: int = 500,
        pairs_file: Path | None = None,
        tune_file: Path | None = None,
        no_neckdown_classes: list[str] | None = None,
        diagnose: bool = False,
        multi_start: int | None = None,
        max_time_sec: int | None = None,
        max_bend_angle: int | None = None,
        timeout_sec: int = 600,
        runtime_dir: Path | None = None,
    ) -> None:
        self.dsn_path = Path(dsn_path).resolve()
        self.ses_path = Path(ses_path).resolve()
        self.report_path = self.ses_path.with_suffix(".fastroute.json")
        self.max_passes = max_passes
        self.min_trace_width_um = min_trace_width_um
        self.copper_to_edge_clearance_um = copper_to_edge_clearance_um
        self.pairs_file = Path(pairs_file).resolve() if pairs_file else None
        self.tune_file = Path(tune_file).resolve() if tune_file else None
        self.no_neckdown_classes = [c.strip() for c in (no_neckdown_classes or []) if c.strip()]
        self.diagnose = diagnose
        self.multi_start = multi_start
        self.max_time_sec = max_time_sec
        self.max_bend_angle = max_bend_angle
        self.timeout_sec = timeout_sec
        self.exe_bin = ensure_fastroute_binary(runtime_dir=runtime_dir)

    def build_command(self) -> list[str]:
        """Build the FastRoute CLI command line."""
        cmd = [
            str(self.exe_bin),
            "-de",
            str(self.dsn_path),
            "-do",
            str(self.ses_path),
            "-mp",
            str(self.max_passes),
            f"--router.min_trace_width_um={self.min_trace_width_um}",
            f"--router.copper_to_edge_clearance_um={self.copper_to_edge_clearance_um}",
            f"--report={self.report_path}",
        ]
        if self.pairs_file is not None:
            cmd.append(f"--pairs={self.pairs_file}")
        if self.tune_file is not None:
            cmd.append(f"--tune={self.tune_file}")
        if self.no_neckdown_classes:
            cmd.append(f"--no-neckdown-classes={','.join(self.no_neckdown_classes)}")
        if self.diagnose:
            cmd.append("--diagnose")
        if self.multi_start is not None:
            cmd.append(f"--multi-start={self.multi_start}")
        if self.max_time_sec is not None:
            cmd.append(f"--max-time={self.max_time_sec}")
        if self.max_bend_angle is not None:
            cmd.append(f"--router.max_bend_angle={self.max_bend_angle}")
        return cmd

    def run(self, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Execute FastRoute and return routing metrics from stdout + JSON report."""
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
                if "diagnose" in rep:
                    metrics["diagnose"] = rep["diagnose"]
                elif "unrouted" in rep and isinstance(rep["unrouted"], list):
                    metrics["unrouted_details"] = rep["unrouted"]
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
