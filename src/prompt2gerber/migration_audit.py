"""Workspace tool-version tracking, changelog extraction, and migration audit."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prompt2gerber import __version__

logger = logging.getLogger("prompt2gerber.migration_audit")
VERSION_MARKER_FILE = ".prompt2gerber-version"


@dataclass(frozen=True)
class MigrationAuditItem:
    """Single actionable finding produced by auditing an existing PCB workspace."""

    severity: str  # "warn" | "info"
    code: str
    message: str


def read_workspace_tool_version(project_root: Path) -> str | None:
    """Return the recorded `prompt2gerber` CLI version for `project_root`, or `None`."""
    marker = Path(project_root) / VERSION_MARKER_FILE
    if not marker.is_file():
        return None
    raw = marker.read_text(encoding="utf-8").strip()
    return raw or None


def write_workspace_tool_version(project_root: Path, version: str = __version__) -> Path:
    """Write the current `prompt2gerber` CLI version marker into `project_root`."""
    marker = Path(project_root) / VERSION_MARKER_FILE
    marker.write_text(f"{version}\n", encoding="utf-8")
    return marker


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    match = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)", ver.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _find_changelog_path() -> Path | None:
    pkg_dir = Path(__file__).resolve().parent
    candidates = [
        pkg_dir / "CHANGELOG.md",
        pkg_dir.parents[1] / "CHANGELOG.md",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def extract_relevant_changelog(
    from_version: str | None,
    to_version: str = __version__,
    changelog_text: str | None = None,
) -> str:
    """Extract `CHANGELOG.md` sections newer than `from_version` up to `to_version`.

    If `from_version` is `None` or unparseable, returns the latest release section
    (plus `[Unreleased]` if non-empty) so legacy workspaces see recent changes.
    """
    text = changelog_text
    if text is None:
        cl_path = _find_changelog_path()
        if cl_path is None:
            return ""
        text = cl_path.read_text(encoding="utf-8")

    # Split into sections starting with `## [...]`
    section_re = re.compile(r"^##\s+\[([^\]]+)\][^\n]*$", re.MULTILINE)
    matches = list(section_re.finditer(text))
    if not matches:
        return ""

    sections: list[tuple[str, str]] = []
    for idx, m in enumerate(matches):
        label = m.group(1).strip()
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        sections.append((label, body))

    from_sv = _parse_semver(from_version) if from_version else None
    to_sv = _parse_semver(to_version)

    selected: list[str] = []
    if from_sv is None:
        # Legacy workspace without marker: show [Unreleased] (if non-empty) + latest release
        for label, body in sections:
            if label.lower() == "unreleased":
                lines = [ln for ln in body.splitlines()[1:] if ln.strip()]
                if lines:
                    selected.append(body)
            elif _parse_semver(label) is not None:
                selected.append(body)
                break
        return "\n\n".join(selected)

    if to_sv is not None and from_sv >= to_sv:
        return ""

    for label, body in sections:
        if label.lower() == "unreleased":
            lines = [ln for ln in body.splitlines()[1:] if ln.strip()]
            if lines:
                selected.append(body)
            continue
        sv = _parse_semver(label)
        if sv is None:
            continue
        if from_sv < sv and (to_sv is None or sv <= to_sv):
            selected.append(body)

    return "\n\n".join(selected)


def _detect_probable_diff_pairs(net_names: set[str]) -> list[tuple[str, str]]:
    """Detect obvious differential net pairs by naming convention."""
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    suffix_pairs = [
        ("D+", "D-"),
        ("DP", "DN"),
        ("_P", "_N"),
        ("+", "-"),
    ]
    for name in sorted(net_names):
        if name == "CANH" and "CANL" in net_names:
            pair = ("CANH", "CANL")
            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)
            continue
        for pos_suf, neg_suf in suffix_pairs:
            if name.endswith(pos_suf):
                candidate = name[: -len(pos_suf)] + neg_suf
                if candidate in net_names and candidate != name:
                    pair = (name, candidate)
                    if pair not in seen:
                        seen.add(pair)
                        pairs.append(pair)
                    break
    return pairs


def audit_workspace_migration(project_root: Path) -> list[MigrationAuditItem]:
    """Inspect `netlist.json` and `constraints.json` for missing modern rules/fields."""
    root = Path(project_root)
    netlist_path = root / "netlist.json"
    constraints_path = root / "constraints.json"
    items: list[MigrationAuditItem] = []

    netlist_data: dict[str, Any] = {}
    if netlist_path.is_file():
        try:
            loaded = json.loads(netlist_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                netlist_data = loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Ignoring unreadable netlist.json during migration audit: %s", exc)

    constraints_data: dict[str, Any] = {}
    if constraints_path.is_file():
        try:
            loaded = json.loads(constraints_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                constraints_data = loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Ignoring unreadable constraints.json during migration audit: %s", exc)

    if not constraints_data and not netlist_data:
        return items

    # 1. Fabricator profile
    if constraints_data and not constraints_data.get("fabricator_profile"):
        items.append(
            MigrationAuditItem(
                severity="warn",
                code="missing_fabricator_profile",
                message=(
                    "constraints.json has no 'fabricator_profile' ('jlcpcb', 'pcbway', or 'oshpark'); "
                    "add one (or pass --fab) so manufacturer track/via/edge minimums are enforced."
                ),
            )
        )

    # 2. Differential pairs
    net_names = {
        str(n.get("name", "")).strip()
        for n in netlist_data.get("nets", [])
        if isinstance(n, dict) and n.get("name")
    }
    diff_pairs = constraints_data.get("differential_pairs") or []
    probable_pairs = _detect_probable_diff_pairs(net_names)
    if probable_pairs and not diff_pairs:
        pair_desc = ", ".join(f"{p}/{n}" for p, n in probable_pairs[:4])
        items.append(
            MigrationAuditItem(
                severity="warn",
                code="missing_differential_pairs",
                message=(
                    f"Probable differential pair(s) detected in netlist.json ({pair_desc}), "
                    "but constraints.json 'differential_pairs' is empty; declare them (and add their "
                    "net class to 'no_neckdown_classes') so FastRoute tunes skew and gap."
                ),
            )
        )
    elif diff_pairs and not (constraints_data.get("no_neckdown_classes") or []):
        items.append(
            MigrationAuditItem(
                severity="info",
                code="missing_no_neckdown_classes",
                message=(
                    "constraints.json declares 'differential_pairs' without 'no_neckdown_classes'; "
                    "consider adding the differential net class to 'no_neckdown_classes'."
                ),
            )
        )

    # 3. Bring-up TestPoints
    components = netlist_data.get("components", [])
    tp_nets: set[str] = set()
    for comp in components:
        if not isinstance(comp, dict):
            continue
        role = str(comp.get("role", "")).lower()
        sym = str(comp.get("symbol", "")).lower()
        ref = str(comp.get("ref", "")).upper()
        if role == "test_point" or "testpoint" in sym or ref.startswith("TP"):
            for net in netlist_data.get("nets", []):
                if not isinstance(net, dict):
                    continue
                for conn in net.get("connections", []):
                    if isinstance(conn, dict) and str(conn.get("ref", "")).upper() == ref:
                        tp_nets.add(str(net.get("name", "")))
    expected_rails = {"GND"} | {str(r) for r in netlist_data.get("power_rails", []) if r}
    missing_tps = sorted(r for r in expected_rails if r in net_names and r not in tp_nets)
    if components and missing_tps:
        items.append(
            MigrationAuditItem(
                severity="info",
                code="missing_test_points",
                message=(
                    f"Missing TestPoint components for rail(s): {', '.join(missing_tps)} "
                    "(needed for fab/reports/bringup.md probe-point tables)."
                ),
            )
        )

    # 4. 4+ layer net_classes layer/via hints
    board_layers = int((constraints_data.get("board") or {}).get("layers", 2))
    net_classes = constraints_data.get("net_classes") or {}
    if board_layers >= 4 and len(net_classes) <= 1 and len(net_names) >= 8:
        items.append(
            MigrationAuditItem(
                severity="info",
                code="default_only_net_classes_4l",
                message=(
                    "4+ layer board only defines default net_classes; consider adding dedicated "
                    "power/high-speed classes with 'via_diameter_mm', 'via_drill_mm', or 'layers'."
                ),
            )
        )

    return items


def format_update_report(
    from_version: str | None,
    to_version: str,
    changelog_excerpt: str,
    audit_items: list[MigrationAuditItem],
) -> str:
    """Format changelog excerpt (first) followed by the workspace migration audit."""
    lines: list[str] = []
    from_label = from_version or "unknown"
    lines.append(f"Version transition: {from_label} -> {to_version}")

    if changelog_excerpt.strip():
        lines.append("")
        lines.append("=== Relevant Changelog ===")
        lines.append(changelog_excerpt.strip())

    lines.append("")
    lines.append("=== Workspace Migration Audit ===")
    if not audit_items:
        lines.append("OK: No migration issues detected in netlist.json / constraints.json.")
    else:
        for item in audit_items:
            tag = "WARN" if item.severity == "warn" else "INFO"
            lines.append(f"[{tag}] ({item.code}) {item.message}")

    return "\n".join(lines)
