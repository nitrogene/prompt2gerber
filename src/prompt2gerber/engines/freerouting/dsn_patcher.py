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
            width_mm = float(cfg.get("track_width_mm", cfg.get("width_mm", 0.25)))
            clearance_mm = float(cfg.get("clearance_mm", 0.20))
            for net_name in cfg.get("nets", []):
                self.net_to_rule[net_name] = {
                    "class_name": cls_name,
                    "track_width_mm": width_mm,
                    "clearance_mm": clearance_mm,
                }

    def resolve_net_rule(self, net_name: str) -> dict[str, Any]:
        """Return `{class_name, track_width_mm, clearance_mm}` for a given net."""
        clean_name = net_name.strip("'\"")
        if clean_name in self.net_to_rule:
            return self.net_to_rule[clean_name]
        return {
            "class_name": "default",
            "track_width_mm": float(
                self.default_class_cfg.get(
                    "track_width_mm", self.default_class_cfg.get("width_mm", 0.25)
                )
            ),
            "clearance_mm": float(self.default_class_cfg.get("clearance_mm", 0.20)),
        }

    def patch(self, dsn_content: str) -> str:
        """Split/override Specctra `(class ...)` blocks using `constraints.json` net classes."""
        if not self.net_classes_cfg:
            return dsn_content

        unit, _ = parse_resolution(dsn_content)
        class_rule_re = re.compile(
            r"(\(class\s+([^\s()]+)\s+(.*?)\s*\(rule\s*\(width\s+[0-9.]+\)\s*\(clearance\s+[0-9.]+\)\s*\)\s*\))",
            re.DOTALL,
        )

        def _replace(match: re.Match[str]) -> str:
            orig_cls_name = match.group(2)
            inner = match.group(3)
            # Separate leading net tokens from optional sub-expressions like `(circuit ...)`
            sub_idx = inner.find("(")
            if sub_idx != -1:
                nets_raw = inner[:sub_idx]
                extra_sub = inner[sub_idx:].strip()
            else:
                nets_raw = inner
                extra_sub = ""

            net_tokens = [tok for tok in nets_raw.split() if tok.strip()]
            if not net_tokens:
                rule = self.resolve_net_rule("default")
                w_units = mm_to_dsn_units(max(0.20, rule["track_width_mm"]), unit)
                cl_units = mm_to_dsn_units(rule["clearance_mm"], unit)
                sub_part = f"      {extra_sub}\n" if extra_sub else ""
                return (
                    f"(class {orig_cls_name}\n"
                    f"{sub_part}"
                    f"      (rule (width {w_units:.2f}) (clearance {cl_units:.2f}))\n"
                    f"    )"
                )

            grouped: dict[str, tuple[dict[str, Any], list[str]]] = {}
            for tok in net_tokens:
                rule = self.resolve_net_rule(tok)
                cls_key = str(rule["class_name"])
                if cls_key not in grouped:
                    grouped[cls_key] = (rule, [])
                grouped[cls_key][1].append(tok)

            blocks: list[str] = []
            for cls_key, (rule, cls_nets) in grouped.items():
                out_name = orig_cls_name if len(grouped) == 1 else f"{orig_cls_name}_{cls_key}"
                w_units = mm_to_dsn_units(max(0.20, rule["track_width_mm"]), unit)
                cl_units = mm_to_dsn_units(rule["clearance_mm"], unit)
                nets_joined = " ".join(cls_nets)
                sub_part = f"      {extra_sub}\n" if extra_sub else ""
                blocks.append(
                    f"(class {out_name} {nets_joined}\n"
                    f"{sub_part}"
                    f"      (rule (width {w_units:.2f}) (clearance {cl_units:.2f}))\n"
                    f"    )"
                )
            return "\n    ".join(blocks)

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
