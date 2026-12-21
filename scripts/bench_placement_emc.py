"""Fast placement-only EMC benchmark across sandbox-agent workspaces.

Evaluates `place_board()` without running FastRoute so EMC placement heuristics
(`power-001` decoupling, `power-004` rigid/SMPS loops, `if-002` ESD inline) can be
benchmarked across multiple seeds in under a minute.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from prompt2gerber.engines.fanout import snapshot_with_placement
from prompt2gerber.engines.placer.annealer import place_board
from prompt2gerber.engines.placer.emc_physics import compute_post_routing_emc_metrics
from prompt2gerber.kicad.pcb_adapter import extract_board_geometry
from prompt2gerber.schemas import BoardConstraints, PcbManifest

DEFAULT_PROJECTS = ("OBD2Scanner", "OpenHVAC", "IndustrialEth", "LoRaNode", "UsbAudio")


def _max_rigid_span(placements: dict[str, dict[str, float | str]], manifest: PcbManifest | None) -> float:
    if manifest is None or not manifest.rigid_groups:
        return 0.0
    worst = 0.0
    for grp in manifest.rigid_groups:
        if not isinstance(grp, dict):
            continue
        raw = grp.get("components") or grp.get("members") or grp.get("refs") or []
        pts = [
            (float(placements[str(r)]["x_mm"]), float(placements[str(r)]["y_mm"]))
            for r in raw
            if str(r) in placements
        ]
        if len(pts) >= 2:
            span = max(
                max(p[0] for p in pts) - min(p[0] for p in pts),
                max(p[1] for p in pts) - min(p[1] for p in pts),
            )
            worst = max(worst, span)
    return worst


def main() -> None:
    parser = argparse.ArgumentParser(description="Placement-only EMC benchmark")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("sandbox-agent"),
        help="Root directory containing benchmark workspaces.",
    )
    parser.add_argument(
        "--projects",
        nargs="*",
        default=list(DEFAULT_PROJECTS),
        help="Workspace names to benchmark.",
    )
    parser.add_argument("--iterations", type=int, default=4000)
    parser.add_argument("--seeds", type=int, default=3)
    args = parser.parse_args()

    print(
        f"{'Project':16s} {'Seed':>4s} {'HPWL':>8s} {'Ov':>3s} {'OOB':>3s} "
        f"{'MaxDec':>7s} {'ESDoff':>6s} {'MaxRgd':>7s} {'U4-L1':>7s}"
    )
    print("-" * 74)
    for proj in args.projects:
        ws = args.root / proj
        pcb = ws / f"{proj}.kicad_pcb"
        if not pcb.is_file():
            continue
        snap = extract_board_geometry(pcb)
        cons = BoardConstraints.model_validate_json((ws / "constraints.json").read_text(encoding="utf-8"))
        manifest_path = ws / "manifest.json"
        man = PcbManifest.model_validate_json(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
        for seed in range(1, args.seeds + 1):
            res = place_board(snap, cons, manifest=man, iterations=args.iterations, seed=seed)
            placed_snap = snapshot_with_placement(snap, res.placements)
            emc = compute_post_routing_emc_metrics(placed_snap, cons)
            dec_over = emc.get("decoupling_over_limit") or []
            max_dec = max((float(d.get("dist_mm", 0.0)) for d in dec_over), default=0.0)
            esd_off = sum(1 for e in (emc.get("esd_inline") or []) if not e.get("is_ordered", True))
            max_rgd = _max_rigid_span(res.placements, man)
            u4_l1 = "-"
            if "U4" in res.placements and "L1" in res.placements:
                d = math.hypot(
                    float(res.placements["U4"]["x_mm"]) - float(res.placements["L1"]["x_mm"]),
                    float(res.placements["U4"]["y_mm"]) - float(res.placements["L1"]["y_mm"]),
                )
                u4_l1 = f"{d:6.1f}"
            print(
                f"{proj:16s} {seed:4d} {res.hpwl_mm:8.1f} {res.overlaps:3d} {res.out_of_bounds:3d} "
                f"{max_dec:7.1f} {esd_off:6d} {max_rgd:7.1f} {u4_l1:>7s}"
            )


if __name__ == "__main__":
    main()
