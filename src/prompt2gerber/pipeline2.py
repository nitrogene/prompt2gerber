"""Pipeline 2 orchestrator: netlist.json + constraints.json -> PCB -> FreeRouting -> Gerber + DRC."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from prompt2gerber.engines.freerouting.dsn_metrics import SesMetrologyReport, analyze_ses_file
from prompt2gerber.engines.freerouting.dsn_patcher import patch_dsn_file
from prompt2gerber.engines.freerouting.router import FreeRoutingRunner
from prompt2gerber.engines.placer import PlacementResult, place_board
from prompt2gerber.engines.stitcher import compute_stitching_vias
from prompt2gerber.kicad.pcb_adapter import (
    DrcReport,
    add_stitching_vias,
    apply_placement,
    build_pcb_from_netlist,
    export_dsn,
    export_gerbers_and_previews,
    extract_board_geometry,
    import_ses,
    run_drc,
)
from prompt2gerber.schemas import BoardConstraints, Netlist, PcbManifest


@dataclass(frozen=True)
class Pipeline2Result:
    """Outputs and verification status produced by Pipeline 2."""

    workspace: Path
    pcb_file: Path
    dsn_file: Path
    ses_file: Path
    placement: PlacementResult
    routing_metrics: dict[str, Any]
    ses_metrology: SesMetrologyReport | None
    stitching_vias_added: int
    drc: DrcReport
    gerber_files: list[Path]
    drill_files: list[Path]
    svg_preview: Path


def run_pipeline2(
    workspace_dir: Path,
    place_iterations: int = 1500,
    route_passes: int = 10,
) -> Pipeline2Result:
    """Execute the deterministic PCB layout, autorouting, DRC, and Gerber export pipeline."""
    ws = Path(workspace_dir).resolve()
    netlist_path = ws / "netlist.json"
    constraints_path = ws / "constraints.json"
    manifest_path = ws / "manifest.json"

    if not netlist_path.is_file():
        raise FileNotFoundError(f"Missing netlist.json in {ws}")
    if not constraints_path.is_file():
        raise FileNotFoundError(f"Missing constraints.json in {ws}")

    netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    constraints = BoardConstraints.model_validate(
        json.loads(constraints_path.read_text(encoding="utf-8"))
    )
    manifest = (
        PcbManifest.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))
        if manifest_path.is_file()
        else None
    )

    project_name = netlist.project or ws.name
    pcb_file = ws / f"{project_name}.kicad_pcb"
    dsn_file = ws / "routing" / f"{project_name}.dsn"
    ses_file = ws / "routing" / f"{project_name}.ses"
    gerbers_dir = ws / "fab" / "gerbers"
    reports_dir = ws / "fab" / "reports"
    local_fp_dir = ws / "libs" / "footprints"

    # 1. Build initial .kicad_pcb from netlist + constraints
    build_pcb_from_netlist(
        netlist=netlist,
        constraints=constraints,
        pcb_path=pcb_file,
        local_footprints_dir=local_fp_dir,
    )

    # 2. Extract live geometry -> optimize placement -> apply placement
    snapshot = extract_board_geometry(pcb_file)
    placement = place_board(
        snapshot=snapshot,
        constraints=constraints,
        manifest=manifest,
        iterations=place_iterations,
    )
    apply_placement(pcb_file, placement.placements)

    # 3. Export DSN -> patch net classes -> run headless FreeRouting -> import SES
    export_dsn(pcb_file, dsn_file)
    patch_dsn_file(dsn_file, constraints)
    router = FreeRoutingRunner(dsn_path=dsn_file, ses_path=ses_file, max_passes=route_passes)
    routing_metrics = router.run()
    ses_metrology: SesMetrologyReport | None = None
    if ses_file.is_file():
        import_ses(pcb_file, ses_file)
        ses_metrology = analyze_ses_file(ses_file)

    # 4. Compute and inject ground-plane stitching vias (after placement & routing)
    post_snapshot = extract_board_geometry(pcb_file)
    vias = compute_stitching_vias(post_snapshot, constraints)
    stitching_vias_added = add_stitching_vias(pcb_file, [asdict(v) for v in vias])

    # 5. Run DRC and export Gerbers / Excellon / SVG preview
    drc = run_drc(pcb_file, reports_dir / "drc.json")
    gerber_files, drill_files, svg_preview = export_gerbers_and_previews(
        pcb_path=pcb_file,
        gerbers_dir=gerbers_dir,
        reports_dir=reports_dir,
        layers=constraints.board.layers,
    )

    return Pipeline2Result(
        workspace=ws,
        pcb_file=pcb_file,
        dsn_file=dsn_file,
        ses_file=ses_file,
        placement=placement,
        routing_metrics=routing_metrics,
        ses_metrology=ses_metrology,
        stitching_vias_added=stitching_vias_added,
        drc=drc,
        gerber_files=gerber_files,
        drill_files=drill_files,
        svg_preview=svg_preview,
    )
