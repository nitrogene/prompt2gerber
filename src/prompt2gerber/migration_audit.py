"""Workspace tool-version tracking, changelog extraction, and migration audit."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prompt2gerber import __version__
from prompt2gerber.kb import get_rule_thresholds

logger = logging.getLogger("prompt2gerber.migration_audit")
VERSION_MARKER_FILE = ".prompt2gerber-version"


@dataclass(frozen=True)
class MigrationAuditItem:
    """Single actionable finding produced by auditing an existing PCB workspace."""

    severity: str  # "warn" | "info"
    code: str
    message: str
    rule_id: str | None = None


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

    # 2b. Optional top-lid display cutouts (`top_cutouts`)
    if not (constraints_data.get("top_cutouts") or []):
        display_refs = [
            kz.get("name", "")
            for kz in (constraints_data.get("keepout_zones") or [])
            if isinstance(kz, dict)
            and any(tok in str(kz.get("name", "")).lower() for tok in ("display", "screen", "oled", "tft", "lcd"))
        ]
        if display_refs:
            items.append(
                MigrationAuditItem(
                    severity="info",
                    code="missing_top_cutouts",
                    message=(
                        f"constraints.json defines display-related keepout zone(s) {display_refs} "
                        "without 'top_cutouts'; add 'top_cutouts' if the top enclosure lid needs a screen window."
                    ),
                )
            )

    # 3. Bring-up TestPoints
    raw_components = netlist_data.get("components", {})
    if isinstance(raw_components, dict):
        components_list = [
            {"ref": str(ref), **comp}
            for ref, comp in raw_components.items()
            if isinstance(comp, dict)
        ]
    elif isinstance(raw_components, list):
        components_list = [c for c in raw_components if isinstance(c, dict)]
    else:
        components_list = []

    tp_nets: set[str] = set()
    for comp in components_list:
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
    if components_list and missing_tps:
        items.append(
            MigrationAuditItem(
                severity="info",
                code="missing_test_points",
                rule_id="dfm-006",
                message=(
                    f"Missing TestPoint components for rail(s): {', '.join(missing_tps)} "
                    "(needed for docs/bringup.md probe-point tables)."
                ),
            )
        )

    if netlist_path.is_file() and not (root / "README.md").is_file():
        items.append(
            MigrationAuditItem(
                severity="info",
                code="missing_project_readme",
                message=(
                    "Missing root README.md; create one summarizing the design and linking to "
                    "docs/bringup.md and fab/reports/build_report.md."
                ),
            )
        )

    # 4. Validate explicit high_speed_nets against netlist (KB: si-005)
    hs_list = constraints_data.get("high_speed_nets") or []
    if isinstance(hs_list, list) and net_names:
        unknown_hs = sorted(str(n) for n in hs_list if str(n) not in net_names)
        if unknown_hs:
            items.append(
                MigrationAuditItem(
                    severity="warn",
                    code="unknown_high_speed_net",
                    rule_id="si-005",
                    message=(
                        f"constraints.json high_speed_nets references net(s) not in netlist.json: "
                        f"{', '.join(unknown_hs)}"
                    ),
                )
            )

    # 5. Fine-pitch QFN/BGA vs wide default net_classes (KB: rules-003)
    rules_003 = get_rule_thresholds(
        "rules-003",
        {
            "default_track_width_warn_mm": 0.22,
            "default_clearance_warn_mm": 0.18,
            "power_track_width_warn_mm": 0.35,
        },
    )
    default_tw_warn = float(rules_003.get("default_track_width_warn_mm", 0.22))
    default_cl_warn = float(rules_003.get("default_clearance_warn_mm", 0.18))
    power_tw_warn = float(rules_003.get("power_track_width_warn_mm", 0.35))
    net_classes = constraints_data.get("net_classes") or {}
    default_nc = net_classes.get("default") if isinstance(net_classes, dict) else None
    has_fine_pitch = any(
        re.search(
            r"(bga|cabga|fbga|tfbga|bg\d{2,3}|p0\.[345]\d*mm|qfn-?56|qfn-?64|tqfp-?144|lqfp-?144)",
            f"{c.get('footprint', '')} {c.get('symbol', '')} {c.get('mpn', '')}",
            re.IGNORECASE,
        )
        for c in components_list
    )
    if has_fine_pitch and isinstance(net_classes, dict):
        if isinstance(default_nc, dict):
            raw_tw = default_nc.get("track_width_mm")
            if raw_tw is None:
                raw_tw = default_nc.get("width_mm")
            tw = float(raw_tw if raw_tw is not None else 0.25)
            raw_cl = default_nc.get("clearance_mm")
            cl = float(raw_cl if raw_cl is not None else 0.20)
            if tw >= default_tw_warn or cl >= default_cl_warn:
                items.append(
                    MigrationAuditItem(
                        severity="warn",
                        code="fine_pitch_rule_too_wide",
                        rule_id="rules-003",
                        message=(
                            f"Fine-pitch QFN/TQFP/BGA package detected while net_classes.default uses "
                            f"track_width_mm={tw:g} / clearance_mm={cl:g}; consider tightening toward "
                            "fabricator minimums (e.g. 0.127-0.15mm on JLCPCB) to avoid escape blocks."
                        ),
                    )
                )
        power_nc = net_classes.get("POWER") or net_classes.get("power")
        if isinstance(power_nc, dict):
            raw_ptw = power_nc.get("track_width_mm")
            if raw_ptw is None:
                raw_ptw = power_nc.get("width_mm")
            ptw = float(raw_ptw if raw_ptw is not None else 0.25)
            if ptw >= power_tw_warn:
                items.append(
                    MigrationAuditItem(
                        severity="warn",
                        code="fine_pitch_power_too_wide",
                        rule_id="rules-003",
                        message=(
                            f"Fine-pitch package detected while net_classes.POWER uses track_width_mm={ptw:g}; "
                            "consider <= 0.25mm so power pins on 0.4-0.5mm pitch ICs are not blocked."
                        ),
                    )
                )

    # 5b. IPC-2221 power rail trace width check when max_current_a is declared (KB: power-006)
    power_rails = netlist_data.get("power_rails") or {}
    plane_set = {str(p) for p in (constraints_data.get("plane_nets") or [])}
    if isinstance(power_rails, dict) and isinstance(net_classes, dict):
        from prompt2gerber.engines.placer.emc_physics import compute_ipc2221_min_width_mm

        default_w_raw = default_nc.get("track_width_mm") if isinstance(default_nc, dict) else None
        if default_w_raw is None and isinstance(default_nc, dict):
            default_w_raw = default_nc.get("width_mm")
        default_w = float(default_w_raw if default_w_raw is not None else 0.25)

        for rail_name, rail_cfg in sorted(power_rails.items()):
            if not isinstance(rail_cfg, dict) or rail_name in plane_set:
                continue
            raw_cur = (
                rail_cfg.get("max_current_a")
                or rail_cfg.get("current_a")
                or rail_cfg.get("imax_a")
            )
            if raw_cur is None:
                continue
            req_w = compute_ipc2221_min_width_mm(float(raw_cur))
            configured_w = default_w
            for cls_cfg in net_classes.values():
                if isinstance(cls_cfg, dict) and rail_name in (cls_cfg.get("nets") or []):
                    rw = cls_cfg.get("track_width_mm") or cls_cfg.get("width_mm")
                    if rw is not None:
                        configured_w = float(rw)
                    break
            if configured_w + 1e-6 < req_w:
                items.append(
                    MigrationAuditItem(
                        severity="warn",
                        code="power_trace_too_narrow",
                        rule_id="power-006",
                        message=(
                            f"Power rail '{rail_name}' ({float(raw_cur):g} A) requires >={req_w:g} mm "
                            f"per IPC-2221 (10C rise, 1 oz), but net_classes uses {configured_w:g} mm."
                        ),
                    )
                )

    # 5. Layer count vs BGA/pin density (KB: stackup-001, bga-001)
    stackup_001 = get_rule_thresholds(
        "stackup-001",
        {"min_layers_for_diff_pairs": 4, "min_layers_for_large_bga": 6},
    )
    min_bga_layers = int(stackup_001.get("min_layers_for_large_bga", 6))
    min_diff_layers = int(stackup_001.get("min_layers_for_diff_pairs", 4))
    board_cfg = constraints_data.get("board") or {}
    board_layers = int(board_cfg.get("layers", 2))
    large_bga_refs: list[str] = []
    for c in components_list:
        text = f"{c.get('footprint', '')} {c.get('symbol', '')} {c.get('mpn', '')}"
        if re.search(r"(bg(?:25[6-9]|2[6-9]\d|[3-9]\d{2})|bga[-_]?(?:25[6-9]|2[6-9]\d|[3-9]\d{2}))", text, re.IGNORECASE):
            large_bga_refs.append(str(c.get("ref", "?")))
    if board_layers < min_bga_layers and large_bga_refs:
        items.append(
            MigrationAuditItem(
                severity="warn",
                code="layer_count_vs_package_density",
                rule_id="bga-001",
                message=(
                    f"Large BGA (>=200 pins: {', '.join(large_bga_refs)}) on a {board_layers}-layer board; "
                    "4 layers typically cannot escape >=200-pin BGAs cleanly. Upgrade to 6+ layers or "
                    "switch to a TQFP/QFN package."
                ),
            )
        )
    if board_layers < min_diff_layers and diff_pairs:
        items.append(
            MigrationAuditItem(
                severity="info",
                code="layer_count_vs_diff_pairs",
                rule_id="stackup-001",
                message=(
                    "Differential pairs declared on a 2-layer board; consider 4 layers so signals "
                    "have a dedicated adjacent GND reference plane."
                ),
            )
        )

    # 6. Single-layer restriction on differential pairs on dense 4+ layer boards (KB: if-004)
    if board_layers >= min_diff_layers and has_fine_pitch and isinstance(net_classes, dict):
        diff_net_names = {
            str(dp.get(k, "")).strip()
            for dp in diff_pairs
            if isinstance(dp, dict)
            for k in ("p", "n")
            if dp.get(k)
        }
        restricted_classes: list[str] = []
        for cls_name, cls_cfg in net_classes.items():
            if not isinstance(cls_cfg, dict):
                continue
            cls_layers = cls_cfg.get("layers", cls_cfg.get("allowed_layers"))
            if not isinstance(cls_layers, list) or len(cls_layers) != 1:
                continue
            cls_nets = {str(n).strip() for n in cls_cfg.get("nets", [])}
            if (cls_nets & diff_net_names) or any(
                k in str(cls_name).upper() for k in ("TMDS", "HDMI", "USB", "DIFF")
            ):
                restricted_classes.append(str(cls_name))
        if restricted_classes:
            items.append(
                MigrationAuditItem(
                    severity="warn",
                    code="single_layer_diff_pair_on_dense_board",
                    rule_id="if-004",
                    message=(
                        f"Net class(es) {', '.join(restricted_classes)} restrict differential pairs to a single "
                        "layer on a dense fine-pitch board; allow ['F.Cu', 'B.Cu'] so pairs can escape without blocking."
                    ),
                )
            )

    # 7. 4+ layer net_classes layer/via hints (KB: stackup-003)
    if board_layers >= 4 and len(net_classes) <= 1 and len(net_names) >= 8:
        items.append(
            MigrationAuditItem(
                severity="info",
                code="default_only_net_classes_4l",
                rule_id="stackup-003",
                message=(
                    "4+ layer board only defines default net_classes; consider adding dedicated "
                    "power/high-speed classes with 'via_diameter_mm', 'via_drill_mm', or 'layers'."
                ),
            )
        )

    # 8. Check if net_classes restricts layers to inner-only without F.Cu/B.Cu
    for cls_name, cls_cfg in net_classes.items():
        if not isinstance(cls_cfg, dict):
            continue
        cls_layers = cls_cfg.get("layers", cls_cfg.get("allowed_layers"))
        if (
            isinstance(cls_layers, list)
            and cls_layers
            and "F.Cu" not in cls_layers
            and "B.Cu" not in cls_layers
        ):
            items.append(
                MigrationAuditItem(
                    severity="warn",
                    code="inner_only_net_class_layers",
                    message=(
                        f"Net class '{cls_name}' restricts layers to {cls_layers} without F.Cu/B.Cu; "
                        "include 'F.Cu' so SMD pads can fan out to vias."
                    ),
                )
            )

    # 9. Check if agent skills directory is missing pcb-3d-review skill
    for skills_dir in (root / ".agents" / "skills", root / ".claude" / "skills"):
        if skills_dir.is_dir() and not (skills_dir / "pcb-3d-review" / "SKILL.md").is_file():
            items.append(
                MigrationAuditItem(
                    severity="info",
                    code="missing_pcb_3d_review_skill",
                    message=(
                        f"{skills_dir.relative_to(root).as_posix()} is missing pcb-3d-review/SKILL.md; "
                        "run `prompt2gerber --update .` to install the 3D visual review skill."
                    ),
                )
            )
            break

    # 10. Info check: critical satellite passives missing `near` hints in netlist.json
    nl_comps = netlist_data.get("components", {})
    if isinstance(nl_comps, dict):
        sat_tokens = ("RREF", "R_REF", "PROGN", "C_TX_P", "C_TX_N", "C_RX_P", "C_RX_N")
        missing_near: list[str] = []
        for ref, comp_cfg in sorted(nl_comps.items()):
            if not isinstance(comp_cfg, dict):
                continue
            ref_up = ref.upper()
            if not any(tok in ref_up for tok in sat_tokens):
                continue
            c_constraints = comp_cfg.get("constraints")
            has_near = bool(
                comp_cfg.get("near")
                or (isinstance(c_constraints, dict) and c_constraints.get("near"))
            )
            if not has_near:
                missing_near.append(ref)
        if missing_near:
            sample = ", ".join(missing_near[:6])
            items.append(
                MigrationAuditItem(
                    severity="info",
                    code="satellite_passives_missing_near",
                    message=(
                        f"Critical passive(s) without `near` hint ({sample}); "
                        'add `near: ["<IC>"]` in netlist.json to keep them close to their target pin.'
                    ),
                )
            )

    # 11. Info check: discrete RF feed nets missing a dedicated `no_neckdown_classes` entry (`if-007`)
    nl_nets = netlist_data.get("nets", {})
    rf_net_names: list[str] = []
    if isinstance(nl_nets, dict):
        rf_net_names = [str(name) for name in nl_nets]
    elif isinstance(nl_nets, list):
        rf_net_names = [
            str(entry["name"])
            for entry in nl_nets
            if isinstance(entry, dict) and entry.get("name")
        ]
    rf_tokens = ("RF_RFO", "RF_IN", "RF_OUT", "RF_MATCH", "ANT_FEED")
    rf_nets = sorted(
        name for name in rf_net_names if any(tok in name.upper() for tok in rf_tokens)
    )
    if rf_nets:
        no_neckdown = {
            str(c).upper() for c in (constraints_data.get("no_neckdown_classes") or [])
        }
        has_rf_class = any("RF" in cls or "ANT" in cls for cls in no_neckdown)
        if not has_rf_class:
            sample = ", ".join(rf_nets[:4])
            items.append(
                MigrationAuditItem(
                    severity="info",
                    code="rf_nets_missing_no_neckdown",
                    rule_id="if-007",
                    message=(
                        f"Discrete RF net(s) detected ({sample}) without an RF class in "
                        "`no_neckdown_classes`; add a dedicated RF `net_class` and keep "
                        "matching passives close with `near` or `rigid_groups`."
                    ),
                )
            )

    # 12. Warn check: components marked `obsolete` or `nrnd` in `netlist.json`
    nl_comps_lc = netlist_data.get("components", {})
    if isinstance(nl_comps_lc, dict):
        flagged_lc: list[str] = []
        for ref, comp_cfg in sorted(nl_comps_lc.items()):
            if not isinstance(comp_cfg, dict):
                continue
            lc = str(comp_cfg.get("lifecycle") or "").strip().lower()
            if lc in ("obsolete", "nrnd"):
                mpn_label = comp_cfg.get("mpn") or ref
                flagged_lc.append(f"{ref} ({mpn_label}: {lc})")
        if flagged_lc:
            sample = ", ".join(flagged_lc[:6])
            items.append(
                MigrationAuditItem(
                    severity="warn",
                    code="obsolete_or_nrnd_component",
                    message=(
                        f"Component(s) with obsolete/NRND lifecycle ({sample}); "
                        "run `prompt2gerber components lookup` to select an active replacement."
                    ),
                )
            )

    # 13. Info check: hand-wired IC matching an available verified reference block (`power-004`)
    if isinstance(nl_comps_lc, dict) and not netlist_data.get("blocks"):
        from prompt2gerber.schemas.block_db import load_block_db

        block_db = load_block_db(workspace_dir=root)
        mpn_to_block: dict[str, str] = {}
        for bid, bdef in block_db.items():
            ic_mpn = str(bdef.fields.get("ic_mpn") or "").strip().upper()
            if ic_mpn:
                mpn_to_block[ic_mpn] = bid
        matched_hints: list[str] = []
        for ref, comp_cfg in sorted(nl_comps_lc.items()):
            if not isinstance(comp_cfg, dict):
                continue
            mpn = str(comp_cfg.get("mpn") or "").strip().upper()
            if mpn and mpn in mpn_to_block:
                matched_hints.append(f"{ref} ({mpn}) -> `{mpn_to_block[mpn]}`")
        if matched_hints:
            sample = ", ".join(matched_hints[:4])
            items.append(
                MigrationAuditItem(
                    severity="info",
                    code="reference_block_available",
                    rule_id="power-004",
                    message=(
                        f"Pre-routed reference block(s) available for hand-wired IC(s): {sample}. "
                        "Inspect with `prompt2gerber blocks show <id>` and declare under `netlist.json -> blocks` "
                        "to reuse validated placement and locked hot-loop routing."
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
            kb_suffix = f" [KB: {item.rule_id}]" if item.rule_id else ""
            lines.append(f"[{tag}] ({item.code}) {item.message}{kb_suffix}")

    return "\n".join(lines)
