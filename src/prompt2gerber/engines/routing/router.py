"""Headless FastRoute CLI runner, constraint file generators, and report parser.

KB references: `bga-004` (SMD fanout), `bga-005` (GND class skipping guard), `rules-003` (no-neckdown & bounded neck-down), `si-002` / `si-003` (diff pairs & length tuning), `dfm-001` (edge clearance).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prompt2gerber.engines.routing.fastroute_manager import ensure_fastroute_binary
from prompt2gerber.fabricators import get_fabricator_profile
from prompt2gerber.schemas.constraints import BoardConstraints

logger = logging.getLogger("prompt2gerber.routing.router")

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


def compute_adaptive_max_time_sec(
    nets_count: int,
    fanout_enabled: bool = False,
    *,
    layers: int = 2,
    pads_count: int = 0,
) -> int:
    """Compute a deterministic FastRoute wall-clock cap (300..1800 s) from board complexity."""
    base = 180 + max(0, nets_count) * 4 + (60 if fanout_enabled else 0)
    if layers >= 6:
        base += 240
    if pads_count >= 250:
        base += min(480, pads_count - 200)
    cap = 1800 if (layers >= 6 or nets_count >= 100 or pads_count >= 400) else 900
    return max(300, min(cap, base))


def resolve_ignored_gnd_dsn_classes(
    dsn_path: Path,
    constraints: BoardConstraints,
) -> list[str]:
    """Return DSN class name(s) for `plane_nets[0]` (e.g. `GND`) on 4+ layer boards."""
    if constraints.board.layers < 4 or not constraints.plane_nets:
        return []
    dsn_file = Path(dsn_path)
    if not dsn_file.is_file():
        return []
    target_net = min(constraints.plane_nets)
    content = dsn_file.read_text(encoding="utf-8", errors="replace")
    ignored: list[str] = []
    for match in re.finditer(r"\(class\s+([^\s()]+)\s+([^()]+)", content):
        cls_name = match.group(1).strip()
        net_tokens = [tok.strip("'\"") for tok in match.group(2).split() if tok.strip()]
        if net_tokens and all(tok == target_net for tok in net_tokens) and cls_name not in ignored:
            ignored.append(cls_name)
    return ignored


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


@dataclass(frozen=True)
class DiagnoseSummary:
    """Structured summary of FastRoute `--diagnose` unrouted connection analysis."""

    congestion_count: int = 0
    blocked_count: int = 0
    ignored_count: int = 0
    congested_nets: list[str] = field(default_factory=list)
    blocked_nets: list[str] = field(default_factory=list)
    congested_components: set[str] = field(default_factory=set)
    blocked_components: set[str] = field(default_factory=set)
    blocked_reasons: list[str] = field(default_factory=list)


def parse_fastroute_diagnosis(metrics: dict[str, Any]) -> DiagnoseSummary:
    """Extract congestion vs geometry/rule-blocked details from `FastRouteRunner.run()` metrics."""
    raw_diag = metrics.get("diagnosis") or {}
    unrouted_items = metrics.get("unrouted_details") or []

    congested_nets: list[str] = []
    blocked_nets: list[str] = []
    congested_components: set[str] = set()
    blocked_components: set[str] = set()
    blocked_reasons: list[str] = []

    for item in unrouted_items:
        if not isinstance(item, dict):
            continue
        net_name = str(item.get("net", "")).strip()
        diag_block = item.get("diagnosis")
        if not isinstance(diag_block, dict):
            continue
        diag_class = str(diag_block.get("class", "")).lower().strip()

        endpoints: list[str] = []
        for side_key in ("from", "to"):
            side = item.get(side_key)
            if isinstance(side, dict) and side.get("kind") == "pin":
                comp = str(side.get("component", "")).strip()
                if comp:
                    endpoints.append(comp)

        if diag_class == "congestion":
            if net_name and net_name not in congested_nets:
                congested_nets.append(net_name)
            congested_components.update(endpoints)
        elif diag_class == "blocked":
            if net_name and net_name not in blocked_nets:
                blocked_nets.append(net_name)
            blocked_components.update(endpoints)
            reason = ""
            for side_key in ("from_alone", "to_alone"):
                alone = diag_block.get(side_key)
                if isinstance(alone, dict) and alone.get("state") == "Failed":
                    reason = str(alone.get("details", "")).strip()
                    break
            target_desc = f"{net_name} ({', '.join(endpoints)})" if endpoints else net_name
            blocked_reasons.append(f"{target_desc}: {reason}" if reason else target_desc)

    congestion_count = int(raw_diag.get("congestion", len(congested_nets)) or 0)
    blocked_count = int(raw_diag.get("blocked", len(blocked_nets)) or 0)
    ignored_count = int(raw_diag.get("ignored", 0) or 0)

    return DiagnoseSummary(
        congestion_count=congestion_count,
        blocked_count=blocked_count,
        ignored_count=ignored_count,
        congested_nets=congested_nets,
        blocked_nets=blocked_nets,
        congested_components=congested_components,
        blocked_components=blocked_components,
        blocked_reasons=blocked_reasons,
    )


class FastRouteRunner:
    """Execute FastRoute CLI router and parse its JSON report."""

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
        fanout_enabled: bool = False,
        optimizer_mode: str | None = None,
        layer_heights_mm: list[float] | None = None,
        neck_width_um: int | None = None,
        ignore_net_classes: list[str] | None = None,
        initial_session: Path | None = None,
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
        self.fanout_enabled = fanout_enabled
        self.optimizer_mode = optimizer_mode.strip() if optimizer_mode else None
        self.layer_heights_mm = list(layer_heights_mm) if layer_heights_mm else None
        self.neck_width_um = neck_width_um
        self.ignore_net_classes = [c.strip() for c in (ignore_net_classes or []) if c.strip()]
        self.initial_session = Path(initial_session).resolve() if initial_session else None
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
        if self.fanout_enabled:
            cmd.append("--router.fanout.enabled=true")
        else:
            cmd.append("--router.fanout.enabled=false")
        if self.optimizer_mode:
            cmd.append(f"--optimizer-mode={self.optimizer_mode}")
        if self.layer_heights_mm:
            heights = ",".join(f"{h:g}" for h in self.layer_heights_mm)
            cmd.append(f"--layer-heights={heights}")
        if self.neck_width_um is not None:
            cmd.append(f"--router.neck_width_um={self.neck_width_um}")
        if self.ignore_net_classes:
            cmd.append(
                f"--router.autorouter.ignore_net_classes={','.join(self.ignore_net_classes)}"
            )
        if self.initial_session is not None:
            cmd.append(f"--initial-session={self.initial_session}")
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

        self.ses_path.unlink(missing_ok=True)
        self.report_path.unlink(missing_ok=True)

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        timed_out = False

        def _on_timeout() -> None:
            nonlocal timed_out
            timed_out = True
            logger.error("FastRoute timed out after %ss; terminating.", self.timeout_sec)
            with contextlib.suppress(OSError):
                proc.kill()

        timer = threading.Timer(self.timeout_sec, _on_timeout) if self.timeout_sec > 0 else None
        if timer is not None:
            timer.daemon = True
            timer.start()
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
            proc.wait(timeout=self.timeout_sec if self.timeout_sec > 0 else None)
        except subprocess.TimeoutExpired:
            _on_timeout()
            proc.wait()
        finally:
            if timer is not None:
                timer.cancel()

        duration = round(time.time() - start_time, 2)
        metrics["duration_sec"] = duration
        metrics["timed_out"] = timed_out
        metrics["returncode"] = proc.returncode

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
                if "diagnosis" in rep and isinstance(rep["diagnosis"], dict):
                    metrics["diagnosis"] = rep["diagnosis"]
                if "unrouted" in rep and isinstance(rep["unrouted"], list):
                    metrics["unrouted_details"] = rep["unrouted"]
            except (OSError, ValueError, TypeError):
                pass

        if self.ses_path.exists():
            metrics["output_ses_exists"] = True
            metrics["output_ses_size_bytes"] = self.ses_path.stat().st_size
            if (
                not timed_out
                and proc.returncode in (0, None)
                and metrics["unrouted_items"] == 0
                and metrics["violations"] == 0
            ):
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
