"""Specctra DSN constraint patcher for FreeRouting (ported from OBD2)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from prompt2gerber.schemas import BoardConstraints

logger = logging.getLogger("prompt2gerber.freerouting.dsn_patcher")


def parse_resolution(dsn_content: str) -> tuple[str, float]:
    """Extract `(unit, resolution)` from a Specctra DSN header."""
    match = re.search(r"\(resolution\s+([a-zA-Z_]+)\s+([0-9.]+)\)", dsn_content)
    if match:
        return match.group(1).lower(), float(match.group(2))
    return "mil", 1000.0


def mm_to_dsn_units(mm: float, unit: str) -> float:
    """Convert millimeters to the Specctra DSN rule coordinate unit."""
    if unit == "mil":
        return mm * (1000.0 / 25.4)
    if unit in ("mm", "millimeter"):
        return mm
    if unit in ("um", "micrometer"):
        return mm * 1000.0
    if unit == "inch":
        return mm / 25.4
    return mm * (1000.0 / 25.4)


class DsnPatcher:
    """Inject net-class width and clearance rules from `constraints.json` into Specctra DSN."""

    def __init__(self, constraints: BoardConstraints | dict[str, Any]) -> None:
        raw = (
            constraints.model_dump(mode="json")
            if isinstance(constraints, BoardConstraints)
            else constraints
        )
        self.net_classes_cfg: dict[str, dict[str, Any]] = raw.get("net_classes", {})
        self.default_class_cfg: dict[str, Any] = self.net_classes_cfg.get(
            "default",
            {"track_width_mm": 0.25, "clearance_mm": 0.20},
        )
        self.net_to_rule: dict[str, dict[str, Any]] = {}
        for cls_name, cfg in self.net_classes_cfg.items():
            for net_name in cfg.get("nets", []):
                self.net_to_rule[net_name] = {
                    "class_name": cls_name,
                    "track_width_mm": float(cfg.get("track_width_mm", 0.25)),
                    "clearance_mm": float(cfg.get("clearance_mm", 0.20)),
                }

    def resolve_net_rule(self, net_name: str) -> dict[str, Any]:
        """Return `{class_name, track_width_mm, clearance_mm}` for a given net."""
        clean_name = net_name.strip("'\"")
        if clean_name in self.net_to_rule:
            return self.net_to_rule[clean_name]
        return {
            "class_name": "default",
            "track_width_mm": float(self.default_class_cfg.get("track_width_mm", 0.25)),
            "clearance_mm": float(self.default_class_cfg.get("clearance_mm", 0.20)),
        }

    def patch(self, dsn_content: str) -> str:
        """Apply net-class `(rule (width ...) (clearance ...))` overrides in `dsn_content`."""
        if not self.net_classes_cfg:
            return dsn_content

        unit, _ = parse_resolution(dsn_content)
        class_rule_re = re.compile(
            r"(\(class\s+[^\s()]+\s+([^\n)]+?)\s*\n.*?\(rule\s*\(width\s+[0-9.]+\)\s*\(clearance\s+[0-9.]+\)\s*\))",
            re.DOTALL,
        )

        def _replace(match: re.Match[str]) -> str:
            block = match.group(1)
            nets_str = match.group(2).strip()
            first_net = nets_str.split()[0] if nets_str else "default"
            rule = self.resolve_net_rule(first_net)
            w_units = mm_to_dsn_units(rule["track_width_mm"], unit)
            cl_units = mm_to_dsn_units(rule["clearance_mm"], unit)
            return re.sub(
                r"\(rule\s*\(width\s+[0-9.]+\)\s*\(clearance\s+[0-9.]+\)\s*\)",
                f"(rule (width {w_units:.2f}) (clearance {cl_units:.2f}))",
                block,
            )

        return class_rule_re.sub(_replace, dsn_content)


def patch_dsn_file(
    input_dsn: Path,
    constraints: BoardConstraints | dict[str, Any],
    output_dsn: Path | None = None,
) -> Path:
    """Read a Specctra DSN file, apply net-class rules, and write the patched DSN."""
    src = Path(input_dsn)
    dst = Path(output_dsn) if output_dsn else src
    content = src.read_text(encoding="utf-8")
    patched = DsnPatcher(constraints).patch(content)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(patched, encoding="utf-8")
    return dst
