"""Specctra DSN constraint patcher for FastRoute (ported from OBD2).

KB references: `rules-001` (voltage clearances), `rules-002` (fab minimums), `rules-003` (no 0.20mm clamp on fine-pitch), `rules-005` (via padstacks), `si-002` (diff pairs & no-neckdown), `si-004` (separation rules).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from prompt2gerber.fabricators import get_fabricator_profile
from prompt2gerber.schemas import BoardConstraints

logger = logging.getLogger("prompt2gerber.freerouting.dsn_patcher")


# Tiny guard margin (2 um) so FastRoute/SES integer-grid rounding does not land
# 1 um below KiCad's DRC clearance threshold (LogicAnalyzer16: 0.1190 vs 0.1200 mm)
# without inflating unfixable violations on dense 0.09-0.10 mm HDI pitches.
_DSN_CLEARANCE_ROUNDING_GUARD_MM = 0.002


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


def _extract_copper_layers(dsn_content: str) -> list[str]:
    """Extract declared copper layer names from Specctra `(structure (layer ...))`."""
    layers = re.findall(r"\(layer\s+([^\s()]+)", dsn_content)
    return layers if layers else ["F.Cu", "B.Cu"]


def _format_via_padstack_name(diam_mm: float, drill_mm: float, layer_count: int) -> str:
    """Build a KiCad-compatible Specctra via padstack identifier."""
    diam_um = round(diam_mm * 1000.0)
    drill_um = round(drill_mm * 1000.0)
    return f"Via[0-{max(1, layer_count - 1)}]_{diam_um}:{drill_um}_um"


def _build_circuit_block(
    extra_sub: str,
    custom_via_name: str | None,
    allowed_layers: list[str] | None,
) -> str:
    """Build or update the `(circuit ...)` sub-expression for a Specctra `(class ...)`."""
    if not custom_via_name and not allowed_layers:
        return extra_sub

    text = extra_sub.strip()
    if not text:
        parts: list[str] = []
        if custom_via_name:
            parts.append(f'(use_via "{custom_via_name}")')
        if allowed_layers:
            parts.append(f"(use_layer {' '.join(allowed_layers)})")
        return f"(circuit {' '.join(parts)})"

    if custom_via_name:
        if re.search(r"\(use_via\s+[^)]+\)", text):
            text = re.sub(
                r"\(use_via\s+[^)]+\)",
                f'(use_via "{custom_via_name}")',
                text,
                count=1,
            )
        elif "(circuit" in text:
            text = text.replace("(circuit", f'(circuit\n        (use_via "{custom_via_name}")', 1)

    if allowed_layers:
        layer_expr = f"(use_layer {' '.join(allowed_layers)})"
        if re.search(r"\(use_layer\s+[^)]+\)", text):
            text = re.sub(r"\(use_layer\s+[^)]+\)", layer_expr, text, count=1)
        elif "(circuit" in text:
            text = text.replace("(circuit", f"(circuit\n        {layer_expr}", 1)

    return text


def _inject_via_padstacks(
    dsn_content: str,
    padstacks: dict[str, float],
    unit: str,
    layers: list[str],
) -> str:
    """Register custom via padstacks in `(structure)` and `(library)` if missing."""
    if not padstacks:
        return dsn_content

    updated = dsn_content
    for via_name, diam_mm in padstacks.items():
        # 1. Register in (structure ... (via ...))
        if f'(via "{via_name}"' not in updated and f"(via {via_name})" not in updated:
            via_decl = f'    (via "{via_name}")'
            via_match = re.search(r"([ \t]*\(via\s+[^\n]+\))", updated)
            if via_match:
                updated = updated.replace(via_match.group(1), f"{via_match.group(1)}\n{via_decl}", 1)

        # 2. Define padstack in (library ...) before (network ...)
        if f'(padstack "{via_name}"' not in updated and f"(padstack {via_name}" not in updated:
            diam_units = mm_to_dsn_units(diam_mm, unit)
            diam_str = f"{diam_units:.0f}" if unit == "um" else f"{diam_units:.2f}"
            shapes = "\n".join(f"      (shape (circle {lyr} {diam_str}))" for lyr in layers)
            padstack_block = (
                f'    (padstack "{via_name}"\n'
                f"{shapes}\n"
                f"      (attach off)\n"
                f"    )"
            )
            net_match = re.search(r"\n([ \t]*\(network\b)", updated)
            if net_match:
                # Insert right before the closing ')' of (library ...)
                lib_close_idx = updated.rfind(")", 0, net_match.start())
                if lib_close_idx != -1:
                    updated = (
                        updated[:lib_close_idx]
                        + f"\n{padstack_block}\n  "
                        + updated[lib_close_idx:]
                    )
    return updated


class DsnPatcher:
    """Inject net-class width, clearance, via, and layer rules into Specctra DSN."""

    def __init__(self, constraints: BoardConstraints | dict[str, Any]) -> None:
        raw = (
            constraints.model_dump(mode="json")
            if isinstance(constraints, BoardConstraints)
            else constraints
        )
        self.net_classes_cfg: dict[str, dict[str, Any]] = raw.get("net_classes", {})
        fab_name = raw.get("fabricator_profile")
        self.min_track_width_mm: float = (
            get_fabricator_profile(str(fab_name)).min_track_width_mm if fab_name else 0.127
        )
        self.default_class_cfg: dict[str, Any] = self.net_classes_cfg.get(
            "default",
            {"track_width_mm": 0.25, "clearance_mm": 0.20},
        )
        self.net_to_rule: dict[str, dict[str, Any]] = {}
        for cls_name, cfg in self.net_classes_cfg.items():
            rule = self._parse_class_cfg(cls_name, cfg)
            for net_name in cfg.get("nets", []):
                self.net_to_rule[net_name] = rule

    @staticmethod
    def _parse_class_cfg(cls_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
        width_mm = float(cfg.get("track_width_mm", cfg.get("width_mm", 0.25)))
        clearance_mm = float(cfg.get("clearance_mm", 0.20))
        via_diam = cfg.get("via_diameter_mm")
        via_drill = cfg.get("via_drill_mm")
        raw_layers = cfg.get("layers", cfg.get("allowed_layers"))
        allowed_layers = (
            [str(lyr).strip() for lyr in raw_layers if str(lyr).strip()]
            if isinstance(raw_layers, (list, tuple))
            else None
        )
        return {
            "class_name": cls_name,
            "track_width_mm": width_mm,
            "clearance_mm": clearance_mm,
            "via_diameter_mm": float(via_diam) if via_diam is not None else None,
            "via_drill_mm": float(via_drill) if via_drill is not None else None,
            "allowed_layers": allowed_layers or None,
        }

    def resolve_net_rule(self, net_name: str) -> dict[str, Any]:
        """Return `{class_name, track_width_mm, clearance_mm, via_*, allowed_layers}`."""
        clean_name = net_name.strip("'\"")
        if clean_name in self.net_to_rule:
            return self.net_to_rule[clean_name]
        return self._parse_class_cfg("default", self.default_class_cfg)

    def patch(self, dsn_content: str) -> str:
        """Split/override Specctra `(class ...)` blocks using `constraints.json` net classes."""
        if not self.net_classes_cfg:
            return dsn_content

        unit, _ = parse_resolution(dsn_content)
        copper_layers = _extract_copper_layers(dsn_content)
        copper_layer_set = set(copper_layers)
        custom_padstacks: dict[str, float] = {}

        class_rule_re = re.compile(
            r"(\(class\s+([^\s()]+)\s+(.*?)\s*\(rule\s*\(width\s+[0-9.]+\)\s*\(clearance\s+[0-9.]+\)\s*\)\s*\))",
            re.DOTALL,
        )

        def _resolve_circuit_extras(rule: dict[str, Any]) -> tuple[str | None, list[str] | None]:
            via_diam = rule.get("via_diameter_mm")
            via_drill = rule.get("via_drill_mm")
            via_name: str | None = None
            if via_diam is not None:
                eff_drill = via_drill if via_drill is not None else max(0.2, via_diam - 0.3)
                via_name = _format_via_padstack_name(via_diam, eff_drill, len(copper_layers))
                custom_padstacks[via_name] = via_diam

            raw_layers = rule.get("allowed_layers")
            allowed: list[str] | None = None
            if raw_layers:
                filtered = [lyr for lyr in raw_layers if lyr in copper_layer_set]
                if filtered:
                    if "F.Cu" not in filtered and "B.Cu" not in filtered and "F.Cu" in copper_layer_set:
                        filtered = ["F.Cu", *filtered]
                    allowed = filtered
            return via_name, allowed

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
                w_units = mm_to_dsn_units(max(self.min_track_width_mm, rule["track_width_mm"]), unit)
                cl_units = mm_to_dsn_units(rule["clearance_mm"] + _DSN_CLEARANCE_ROUNDING_GUARD_MM, unit)
                via_name, allowed = _resolve_circuit_extras(rule)
                circuit_str = _build_circuit_block(extra_sub, via_name, allowed)
                sub_part = f"      {circuit_str}\n" if circuit_str else ""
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
                w_units = mm_to_dsn_units(max(self.min_track_width_mm, rule["track_width_mm"]), unit)
                cl_units = mm_to_dsn_units(rule["clearance_mm"] + _DSN_CLEARANCE_ROUNDING_GUARD_MM, unit)
                nets_joined = " ".join(cls_nets)
                via_name, allowed = _resolve_circuit_extras(rule)
                circuit_str = _build_circuit_block(extra_sub, via_name, allowed)
                sub_part = f"      {circuit_str}\n" if circuit_str else ""
                blocks.append(
                    f"(class {out_name} {nets_joined}\n"
                    f"{sub_part}"
                    f"      (rule (width {w_units:.2f}) (clearance {cl_units:.2f}))\n"
                    f"    )"
                )
            return "\n    ".join(blocks)

        patched = class_rule_re.sub(_replace, dsn_content)
        return _inject_via_padstacks(patched, custom_padstacks, unit, copper_layers)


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
