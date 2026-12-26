#!/usr/bin/env python3
"""Check docs/prompt-examples.md against sandbox-agent/ benchmark outputs and docs/assets/.

Usage:
    python scripts/check_prompt_examples.py
    python scripts/check_prompt_examples.py --strict
    python scripts/check_prompt_examples.py --json
    python scripts/check_prompt_examples.py --copy-assets
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DOC_PATH = REPO_ROOT / "docs" / "prompt-examples.md"
SANDBOX_DIR = REPO_ROOT / "sandbox-agent"
ASSETS_DIR = REPO_ROOT / "docs" / "assets"

TABLE_ROW_RE = re.compile(
    r"^\|\s*(\d+)\s*\|\s*\[([^\]]+)\]\(#([^)]+)\)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|$"
)
HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")
SECONDS_RE = re.compile(r"(\d+(?:\.\d+)?)")
NETS_RE = re.compile(r"~?(\d+)")
BOARD_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[x×/]\s*(\d+(?:\.\d+)?)")
DRC_PAIR_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
STATUS_WORD_RE = re.compile(r"\b(verified|observed|proposed)\b", re.IGNORECASE)


def github_slug(heading: str) -> str:
    """Approximate GitHub-flavored Markdown heading anchor slug."""
    text = heading.strip().lower()
    # Remove markdown emphasis markers and inline code backticks.
    text = re.sub(r"[*_`]", "", text)
    # Keep word chars, spaces, and hyphens (GitHub strips punctuation like parentheses, slashes, colons, em-dashes).
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    # Collapse spaces to single hyphens without collapsing double hyphens generated from removed punctuation.
    text = text.replace(" ", "-")
    return text.strip("-")


def strip_md(text: str) -> str:
    return re.sub(r"[*_`]", "", text).strip()


def load_latest_history(project_dir: Path, command: str = "pcb build") -> dict[str, Any] | None:
    history_path = project_dir / "fab" / "reports" / "build_history.jsonl"
    if not history_path.is_file():
        return None
    latest: dict[str, Any] | None = None
    for line in history_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("command") == command:
            latest = rec
    return latest


def load_net_count(project_dir: Path) -> int | None:
    netlist_path = project_dir / "netlist.json"
    if not netlist_path.is_file():
        return None
    try:
        data = json.loads(netlist_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    nets = data.get("nets")
    if isinstance(nets, dict):
        return len(nets)
    if isinstance(nets, list):
        return len(nets)
    return None


def load_board_info(project_dir: Path) -> tuple[int | None, float | None, float | None]:
    constraints_path = project_dir / "constraints.json"
    if not constraints_path.is_file():
        return None, None, None
    try:
        data = json.loads(constraints_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None, None, None
    board = data.get("board")
    if not isinstance(board, dict):
        return None, None, None
    layers = board.get("layers") if isinstance(board.get("layers"), int) else None
    width = float(board["width_mm"]) if isinstance(board.get("width_mm"), (int, float)) else None
    height = float(board["height_mm"]) if isinstance(board.get("height_mm"), (int, float)) else None
    return layers, width, height


def parse_doc(doc_path: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Return (table_rows, headings_by_slug)."""
    lines = doc_path.read_text(encoding="utf-8").splitlines()
    table_rows: list[dict[str, Any]] = []
    headings: dict[str, str] = {}

    for line_no, line in enumerate(lines, start=1):
        m_row = TABLE_ROW_RE.match(line)
        if m_row:
            rank, name, anchor, status, layers, nets, board, runtime, drc, oob, focus = m_row.groups()
            table_rows.append(
                {
                    "line": line_no,
                    "rank": int(rank),
                    "name": name.strip(),
                    "anchor": anchor.strip(),
                    "status": strip_md(status),
                    "layers": int(layers),
                    "nets_raw": nets.strip(),
                    "board_raw": board.strip(),
                    "runtime_raw": runtime.strip(),
                    "drc_raw": strip_md(drc),
                    "oob_raw": oob.strip(),
                    "focus": focus.strip(),
                }
            )
            continue

        m_head = HEADING_RE.match(line)
        if m_head:
            heading_text = m_head.group(2).strip()
            slug = github_slug(heading_text)
            if slug and slug not in headings:
                headings[slug] = heading_text

    return table_rows, headings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify docs/prompt-examples.md against sandbox-agent/ reports and docs/assets/."
    )
    parser.add_argument("--doc", type=Path, default=DOC_PATH, help="Path to prompt-examples.md")
    parser.add_argument("--sandbox", type=Path, default=SANDBOX_DIR, help="Path to sandbox-agent directory")
    parser.add_argument("--assets", type=Path, default=ASSETS_DIR, help="Path to docs/assets directory")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any discrepancy is found")
    parser.add_argument("--json", action="store_true", help="Emit report as JSON")
    parser.add_argument(
        "--copy-assets",
        action="store_true",
        help="Copy missing render_top.png / render_bottom.png from sandbox-agent/ to docs/assets/",
    )
    args = parser.parse_args(argv)

    if not args.doc.is_file():
        print(f"ERROR: Documentation file not found: {args.doc}", file=sys.stderr)
        return 2

    table_rows, headings = parse_doc(args.doc)
    issues: list[dict[str, Any]] = []
    copied: list[str] = []

    def add_issue(kind: str, example: str, message: str) -> None:
        issues.append({"kind": kind, "example": example, "message": message})

    for row in table_rows:
        name = row["name"]
        anchor = row["anchor"]
        project_dir = args.sandbox / name

        # 1. Check anchor exists and status matches heading text.
        heading = headings.get(anchor)
        if heading is None:
            add_issue("broken_anchor", name, f"Table anchor #{anchor} not found in document headings.")
        else:
            m_hs = STATUS_WORD_RE.search(heading)
            if m_hs and m_hs.group(1).lower() != row["status"].lower():
                add_issue(
                    "status_mismatch",
                    name,
                    f"Table status is '{row['status']}' but heading says '{m_hs.group(1)}' ({heading}).",
                )

        # 2. Check assets exist (and optionally copy missing renders).
        asset_slug = name.lower()
        top_dst = args.assets / f"{asset_slug}-3d.png"
        bot_dst = args.assets / f"{asset_slug}-3d-bottom.png"
        top_src = project_dir / "fab" / "reports" / "render_top.png"
        bot_src = project_dir / "fab" / "reports" / "render_bottom.png"

        for label, src, dst in (("top", top_src, top_dst), ("bottom", bot_src, bot_dst)):
            if not dst.is_file():
                if args.copy_assets and src.is_file():
                    args.assets.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    copied.append(str(dst.relative_to(REPO_ROOT)))
                else:
                    add_issue(
                        "missing_asset",
                        name,
                        f"Missing {label} 3D render: {dst.name}"
                        + (" (available in sandbox-agent)" if src.is_file() else " (not found in sandbox-agent)"),
                    )

        # 3. Compare table row against sandbox-agent data if present.
        if not project_dir.is_dir():
            add_issue("missing_sandbox", name, f"No directory found at {project_dir}.")
            continue

        # Layers & Board dimensions
        actual_layers, actual_w, actual_h = load_board_info(project_dir)
        if actual_layers is not None and actual_layers != row["layers"]:
            add_issue(
                "layers_mismatch",
                name,
                f"Table layers={row['layers']} vs constraints.json layers={actual_layers}.",
            )
        m_board = BOARD_RE.search(row["board_raw"])
        if m_board and actual_w is not None and actual_h is not None:
            dw, dh = float(m_board.group(1)), float(m_board.group(2))
            if abs(dw - actual_w) > 0.15 or abs(dh - actual_h) > 0.15:
                add_issue(
                    "board_mismatch",
                    name,
                    f"Table board={dw:g}x{dh:g}mm vs constraints.json={actual_w:g}x{actual_h:g}mm.",
                )

        # Nets
        actual_nets = load_net_count(project_dir)
        if actual_nets is not None:
            is_approx = "~" in row["nets_raw"]
            m_nets = NETS_RE.search(row["nets_raw"])
            if m_nets:
                doc_nets = int(m_nets.group(1))
                if is_approx:
                    add_issue(
                        "approx_nets",
                        name,
                        f"Table uses approximate nets '{row['nets_raw']}' (netlist.json has {actual_nets} nets).",
                    )
                elif doc_nets != actual_nets:
                    add_issue(
                        "nets_mismatch",
                        name,
                        f"Table nets={doc_nets} vs netlist.json nets={actual_nets}.",
                    )

        # Latest build_history.jsonl SCH build ERC check
        sch_hist = load_latest_history(project_dir, command="sch build")
        if sch_hist is not None:
            erc = (sch_hist.get("details") or {}).get("erc") or {}
            if row["status"].lower() == "verified" and erc.get("errors", 0) != 0:
                add_issue(
                    "erc_status_mismatch",
                    name,
                    f"Table marks Verified but latest ERC has errors={erc.get('errors')}.",
                )

        # Latest build_history.jsonl PCB build metrics
        hist = load_latest_history(project_dir, command="pcb build")
        if hist is None:
            add_issue("missing_history", name, "No 'pcb build' entry in fab/reports/build_history.jsonl.")
            continue

        details = hist.get("details") or {}
        drc = details.get("drc") or {}
        placement = details.get("placement") or {}
        actual_dur = hist.get("duration_sec")
        m_sec = SECONDS_RE.search(row["runtime_raw"])
        if m_sec and isinstance(actual_dur, (int, float)):
            doc_dur = float(m_sec.group(1))
            if abs(doc_dur - actual_dur) > 0.5:
                add_issue(
                    "runtime_mismatch",
                    name,
                    f"Table runtime={doc_dur:.1f}s vs build_history.jsonl={actual_dur:.1f}s "
                    f"(version {hist.get('version', '?')}).",
                )

        if drc:
            v = drc.get("violations", 0)
            u = drc.get("unconnected", 0)
            if row["status"].lower() == "verified" and (v != 0 or u != 0):
                add_issue(
                    "drc_status_mismatch",
                    name,
                    f"Table marks Verified but latest DRC has violations={v}, unconnected={u}.",
                )
            m_drc = DRC_PAIR_RE.match(row["drc_raw"])
            if m_drc and (int(m_drc.group(1)) != v or int(m_drc.group(2)) != u):
                add_issue(
                    "drc_mismatch",
                    name,
                    f"Table DRC='{row['drc_raw']}' vs build_history.jsonl={v}/{u}.",
                )

        actual_oob = placement.get("out_of_bounds")
        actual_oob_free = placement.get("oob_free")
        actual_oob_anc = placement.get("oob_anchored")
        m_oob_pair = DRC_PAIR_RE.match(row["oob_raw"])
        if m_oob_pair and isinstance(actual_oob_free, int) and isinstance(actual_oob_anc, int):
            if int(m_oob_pair.group(1)) != actual_oob_free or int(m_oob_pair.group(2)) != actual_oob_anc:
                add_issue(
                    "oob_mismatch",
                    name,
                    f"Table OOB='{row['oob_raw']}' vs build_history.jsonl={actual_oob_free}/{actual_oob_anc}.",
                )
        elif isinstance(actual_oob, int) and row["oob_raw"].isdigit() and int(row["oob_raw"]) != actual_oob:
            add_issue(
                "oob_mismatch",
                name,
                f"Table OOB={row['oob_raw']} vs build_history.jsonl={actual_oob}.",
            )

    result = {
        "doc": str(args.doc),
        "examples_checked": len(table_rows),
        "issue_count": len(issues),
        "copied_assets": copied,
        "issues": issues,
    }

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Checked {len(table_rows)} examples in {args.doc.name}: {len(issues)} issue(s).")
        if copied:
            print(f"Copied {len(copied)} asset(s):")
            for path in copied:
                print(f"  + {path}")
        if issues:
            by_kind: dict[str, list[dict[str, Any]]] = {}
            for item in issues:
                by_kind.setdefault(item["kind"], []).append(item)
            for kind, items in sorted(by_kind.items()):
                print(f"\n[{kind}] ({len(items)})")
                for item in items:
                    print(f"  - {item['example']}: {item['message']}")

    return 1 if (args.strict and issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
