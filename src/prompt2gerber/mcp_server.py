"""Local MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for `prompt2gerber`."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, TextIO

from prompt2gerber import __version__
from prompt2gerber.cli.common import resolve_build_preset
from prompt2gerber.component_lookup import fetch_datasheet_secure, lookup_components
from prompt2gerber.history import append_build_history
from prompt2gerber.kb import get_kb_rule, search_kb
from prompt2gerber.kicad.indexer import (
    get_or_build_kicad_index,
    get_symbol_pins,
    search_kicad_index,
)
from prompt2gerber.orchestrator import run_full_build
from prompt2gerber.pipeline1 import run_pipeline1
from prompt2gerber.pipeline2 import run_pipeline2
from prompt2gerber.schemas.component_db import search_component_catalog

MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_ROOT_ENV_VAR = "PROMPT2GERBER_MCP_ROOT"


def _resolve_mcp_workspace(raw_workspace: Any) -> Path:
    """Resolve `workspace` and enforce `PROMPT2GERBER_MCP_ROOT` confinement when configured."""
    ws = Path(str(raw_workspace if raw_workspace is not None else ".")).expanduser().resolve()
    raw_roots = os.environ.get(MCP_ROOT_ENV_VAR, "").strip()
    if not raw_roots:
        return ws
    allowed_roots = [
        Path(entry.strip()).expanduser().resolve()
        for entry in raw_roots.split(os.pathsep)
        if entry.strip()
    ]
    if allowed_roots and not any(ws.is_relative_to(root) for root in allowed_roots):
        raise PermissionError(
            f"Workspace '{ws}' is outside allowed {MCP_ROOT_ENV_VAR} ({raw_roots})"
        )
    return ws


def _tool_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args["query"])
    kind = str(args.get("kind", "all"))
    limit = int(args.get("limit", 15))
    rebuild = bool(args.get("rebuild", False))
    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None

    out: dict[str, Any] = {}
    if kind in ("all", "db"):
        catalog_entries = search_component_catalog(
            query=query,
            limit=limit,
            workspace_dir=workspace,
        )
        out["db"] = [
            {
                "mpn": entry.get("mpn", ""),
                "manufacturer": entry.get("manufacturer", ""),
                "family": entry.get("family"),
                "role": entry.get("role"),
                "footprint": entry.get("footprint"),
                "symbol": entry.get("symbol"),
                "file": entry.get("file"),
                "status": entry.get("status", "todo"),
            }
            for entry in catalog_entries
        ]

    if kind in ("all", "symbols", "footprints"):
        index = get_or_build_kicad_index(force_rebuild=rebuild)
        out.update(search_kicad_index(index, query=query, kind=kind, limit=limit))

    return out


def _tool_component_lookup(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args["query"])
    raw_providers = args.get("providers")
    providers = [str(p) for p in raw_providers] if isinstance(raw_providers, list) else None
    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    res = lookup_components(
        query,
        providers=providers,
        package=str(args["package"]) if args.get("package") else None,
        in_stock_only=bool(args.get("in_stock_only", True)),
        exclude_obsolete=bool(args.get("exclude_obsolete", True)),
        limit=int(args.get("limit", 10)),
        workspace_dir=workspace,
        fabricator_hint=str(args["fabricator_hint"]) if args.get("fabricator_hint") else None,
        use_cache=bool(args.get("use_cache", True)),
    )
    return res.model_dump(mode="json")


def _tool_component_fetch_datasheet(args: dict[str, Any]) -> dict[str, Any]:
    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    res = fetch_datasheet_secure(
        mpn=str(args["mpn"]) if args.get("mpn") else None,
        url=str(args["url"]) if args.get("url") else None,
        workspace_dir=workspace,
    )
    return res.model_dump(mode="json")


def _tool_component_verify(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.component_verify import verify_component_catalog, verify_component_file

    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    check_urls = bool(args.get("check_urls", False))
    if args.get("file_path"):
        draft_path = _resolve_mcp_workspace(str(args["file_path"]))
        if not draft_path.is_file():
            raise FileNotFoundError(f"Component JSON file not found: {draft_path}")
        _, res = verify_component_file(
            draft_path,
            workspace_dir=workspace,
            check_urls=check_urls,
        )
        return res.model_dump(mode="json")

    report = verify_component_catalog(
        mpn_filter=str(args["mpn"]) if args.get("mpn") else None,
        workspace_dir=workspace,
        check_urls=check_urls,
    )
    return report.model_dump(mode="json")


def _tool_datasheet_extract(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.datasheet_extract import extract_datasheet_info, resolve_datasheet_pdf

    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    pdf_arg = _resolve_mcp_workspace(str(args["pdf_path"])) if args.get("pdf_path") else None
    mpn_arg = str(args["mpn"]) if args.get("mpn") else None
    raw_pages = args.get("pages")
    pages: list[int] | None = (
        [int(p) for p in raw_pages] if isinstance(raw_pages, list) and raw_pages else None
    )
    pdf_path, resolved_mpn = resolve_datasheet_pdf(
        mpn=mpn_arg, pdf_path=pdf_arg, workspace_dir=workspace
    )
    report = extract_datasheet_info(pdf_path, mpn=resolved_mpn, pages=pages)
    return report.model_dump(mode="json")


def _tool_datasheet_render_page(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.datasheet_extract import (
        DEFAULT_RENDER_DPI,
        render_datasheet_page_png,
        resolve_datasheet_pdf,
    )

    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    pdf_arg = _resolve_mcp_workspace(str(args["pdf_path"])) if args.get("pdf_path") else None
    mpn_arg = str(args["mpn"]) if args.get("mpn") else None
    page = int(args["page"])
    dpi = int(args.get("dpi", DEFAULT_RENDER_DPI))
    pdf_path, _ = resolve_datasheet_pdf(mpn=mpn_arg, pdf_path=pdf_arg, workspace_dir=workspace)
    res = render_datasheet_page_png(pdf_path, page, dpi=dpi)
    return res.model_dump(mode="json")


def _tool_component_review(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.datasheet_review import build_component_review
    from prompt2gerber.schemas import ComponentDefinition, load_component_db

    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    pdf_arg = _resolve_mcp_workspace(str(args["pdf_path"])) if args.get("pdf_path") else None
    html_arg = _resolve_mcp_workspace(str(args["html_out"])) if args.get("html_out") else None

    if args.get("file_path"):
        draft_path = _resolve_mcp_workspace(str(args["file_path"]))
        if not draft_path.is_file():
            raise FileNotFoundError(f"Component JSON file not found: {draft_path}")
        comp = ComponentDefinition.model_validate(json.loads(draft_path.read_text(encoding="utf-8")))
    elif args.get("mpn"):
        catalog = load_component_db(workspace_dir=workspace)
        by_upper = {k.upper(): v for k, v in catalog.items()}
        found = by_upper.get(str(args["mpn"]).strip().upper())
        if found is None:
            raise ValueError(f"Unknown component MPN: '{args['mpn']}'")
        comp = found
    else:
        raise ValueError("Provide either `file_path` or `mpn` for component_review.")

    bundle = build_component_review(
        comp,
        workspace_dir=workspace,
        datasheet_path=pdf_arg,
        render_figures=bool(args.get("render_figures", True)),
        write_html=bool(args.get("write_html", False)) or html_arg is not None,
        html_out=html_arg,
    )
    return bundle.model_dump(mode="json")


def _tool_pins(args: dict[str, Any]) -> dict[str, Any]:
    symbol = str(args["symbol"])
    rebuild = bool(args.get("rebuild", False))
    pin_list = get_symbol_pins(symbol, force_rebuild=rebuild)
    return {
        "symbol": symbol,
        "pins": [{"number": p.number, "name": p.name, "type": p.pin_type} for p in pin_list],
    }


def _tool_sch_build(args: dict[str, Any]) -> dict[str, Any]:
    workspace = _resolve_mcp_workspace(args.get("workspace", "."))
    t0 = time.monotonic()
    try:
        res = run_pipeline1(workspace)
    except Exception as exc:
        append_build_history(workspace, "mcp:sch_build", "error", time.monotonic() - t0, error=str(exc))
        raise
    append_build_history(
        workspace,
        "mcp:sch_build",
        "ok" if res.erc.ok else "erc_fail",
        time.monotonic() - t0,
        details={
            "erc": {
                "ok": res.erc.ok,
                "errors": res.erc.errors_count,
                "warnings": res.erc.warnings_count,
            }
        },
    )
    return {
        "ok": res.erc.ok,
        "net_file": str(res.net_file),
        "sch_file": str(res.sch_file),
        "erc": {
            "ok": res.erc.ok,
            "errors": res.erc.errors_count,
            "warnings": res.erc.warnings_count,
        },
        "group_warnings": [
            {"rule": w.rule, "message": w.message} for w in res.group_report.warnings
        ],
    }


def _tool_pcb_build(args: dict[str, Any]) -> dict[str, Any]:
    workspace = _resolve_mcp_workspace(args.get("workspace", "."))
    fab = args.get("fab")
    iters, passes, retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        resolve_build_preset(
            iterations=args.get("iterations"),
            passes=args.get("passes"),
            layout_retries=args.get("layout_retries"),
            max_time_sec=args.get("max_time_sec"),
        )
    )
    t0 = time.monotonic()
    try:
        res = run_pipeline2(
            workspace,
            place_iterations=iters,
            route_passes=passes,
            layout_retries=retries,
            fab=str(fab) if fab is not None else None,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
        )
    except Exception as exc:
        append_build_history(
            workspace,
            "mcp:pcb_build",
            "error",
            time.monotonic() - t0,
            details={"iterations": iters, "passes": passes, "layout_retries": retries},
            error=str(exc),
        )
        raise
    append_build_history(
        workspace,
        "mcp:pcb_build",
        "ok" if res.drc.ok else "drc_fail",
        time.monotonic() - t0,
        details={
            "iterations": iters,
            "passes": passes,
            "layout_retries": retries,
            "stage_timings_sec": res.stage_timings_sec,
            "drc": {
                "ok": res.drc.ok,
                "violations": res.drc.violations_count,
                "unconnected": res.drc.unconnected_count,
            },
        },
    )
    return {
        "ok": res.drc.ok,
        "pcb_file": str(res.pcb_file),
        "placement": asdict(res.placement),
        "routing": res.routing_metrics,
        "stitching_vias_added": res.stitching_vias_added,
        "drc": {
            "ok": res.drc.ok,
            "violations": res.drc.violations_count,
            "unconnected": res.drc.unconnected_count,
            "raw_report_path": str(res.drc.raw_report_path),
        },
        "gerber_count": len(res.gerber_files),
        "drill_count": len(res.drill_files),
        "bom_file": str(res.bom_file) if res.bom_file else None,
        "cpl_file": str(res.cpl_file) if res.cpl_file else None,
        "step_file": str(res.step_file) if res.step_file else None,
        "svg_preview": str(res.svg_preview) if res.svg_preview else None,
    }


def _tool_build(args: dict[str, Any]) -> dict[str, Any]:
    workspace = _resolve_mcp_workspace(args.get("workspace", "."))
    fab = args.get("fab")
    iters, passes, retries, export_svg, multi_start, max_time_sec, max_bend_angle = (
        resolve_build_preset(
            iterations=args.get("iterations"),
            passes=args.get("passes"),
            layout_retries=args.get("layout_retries"),
            max_time_sec=args.get("max_time_sec"),
        )
    )
    t0 = time.monotonic()
    try:
        res = run_full_build(
            workspace,
            place_iterations=iters,
            route_passes=passes,
            fab=str(fab) if fab is not None else None,
            layout_retries=retries,
            export_svg=export_svg,
            multi_start=multi_start,
            max_time_sec=max_time_sec,
            max_bend_angle=max_bend_angle,
        )
    except Exception as exc:
        append_build_history(
            workspace,
            "mcp:build",
            "error",
            time.monotonic() - t0,
            details={"iterations": iters, "passes": passes, "layout_retries": retries},
            error=str(exc),
        )
        raise
    append_build_history(
        workspace,
        "mcp:build",
        "ok" if (res.pipeline1.erc.ok and res.pipeline2.drc.ok) else "failed",
        time.monotonic() - t0,
        details={
            "erc_ok": res.pipeline1.erc.ok,
            "drc_ok": res.pipeline2.drc.ok,
            "drc_violations": res.pipeline2.drc.violations_count,
            "drc_unconnected": res.pipeline2.drc.unconnected_count,
            "pipeline1_sec": res.pipeline1_sec,
            "stage_timings_sec": res.pipeline2.stage_timings_sec,
        },
    )
    return {
        "ok": res.pipeline1.erc.ok and res.pipeline2.drc.ok,
        "erc": {
            "ok": res.pipeline1.erc.ok,
            "errors": res.pipeline1.erc.errors_count,
            "warnings": res.pipeline1.erc.warnings_count,
        },
        "drc": {
            "ok": res.pipeline2.drc.ok,
            "violations": res.pipeline2.drc.violations_count,
            "unconnected": res.pipeline2.drc.unconnected_count,
        },
        "report_json": str(res.report_json),
        "report_md": str(res.report_md),
        "bringup_md": str(res.bringup_md) if res.bringup_md else None,
    }


def _tool_kb_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args["query"])
    limit = int(args.get("limit", 10))
    return {"results": search_kb(query, limit=limit)}


def _tool_kb_show(args: dict[str, Any]) -> dict[str, Any]:
    rule_id = str(args["rule_id"]).strip()
    entry = get_kb_rule(rule_id)
    if entry is None:
        raise ValueError(f"Unknown KB rule_id: '{rule_id}'")
    return entry


def _tool_blocks_search(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.schemas.block_db import search_block_catalog

    query = str(args.get("query", ""))
    family = str(args["family"]).strip() if args.get("family") else None
    max_layers = int(args["max_layers"]) if args.get("max_layers") is not None else None
    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    return {
        "results": search_block_catalog(
            query=query,
            family=family,
            max_layers=max_layers,
            workspace_dir=workspace,
        )
    }


def _tool_blocks_show(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.cli.blocks import format_block_show_payload
    from prompt2gerber.schemas.block_db import load_block_db, resolve_block

    block_id = str(args["block_id"]).strip()
    workspace = _resolve_mcp_workspace(args["workspace"]) if args.get("workspace") else None
    block = resolve_block(block_id, block_db=load_block_db(workspace_dir=workspace))
    if block is None:
        raise ValueError(f"Unknown reference block: '{block_id}'")
    return format_block_show_payload(block)


def _tool_pcb_check(args: dict[str, Any]) -> dict[str, Any]:
    import json

    from prompt2gerber.kicad.anchor_check import check_constraints_preflight
    from prompt2gerber.schemas import Netlist

    workspace = _resolve_mcp_workspace(args.get("workspace", "."))
    netlist_path = workspace / "netlist.json"
    if not netlist_path.is_file():
        raise FileNotFoundError(f"Missing netlist.json in {workspace}")
    netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    issues = check_constraints_preflight(workspace, netlist)
    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": [
            {"severity": i.severity, "rule": i.rule, "message": i.message}
            for i in issues
        ],
    }


def _tool_pcb_inspect(args: dict[str, Any]) -> dict[str, Any]:
    from prompt2gerber.pcb_inspect import inspect_pcb_workspace

    workspace = _resolve_mcp_workspace(args.get("workspace", "."))
    return inspect_pcb_workspace(
        workspace,
        ref=str(args["ref"]).strip() if args.get("ref") else None,
        x_mm=float(args["x_mm"]) if args.get("x_mm") is not None else None,
        y_mm=float(args["y_mm"]) if args.get("y_mm") is not None else None,
        radius_mm=float(args.get("radius_mm", 2.5)),
        include_drc=bool(args.get("drc", False)),
    )


MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search",
        "description": "Search standard KiCad symbols/footprints and the local component DB (including workspace `libs/components/`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "kind": {"type": "string", "enum": ["all", "symbols", "footprints", "db"]},
                "limit": {"type": "integer", "minimum": 1},
                "rebuild": {"type": "boolean"},
                "workspace": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "component_lookup",
        "description": (
            "Provider-agnostic component lookup across local DB (`data/components/` + `libs/components/`) "
            "and keyless public metadata sources, with package-to-KiCad footprint resolution."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "package": {"type": "string"},
                "providers": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["local", "jlcsearch", "mouser", "digikey", "nexar", "lcsc"],
                    },
                },
                "in_stock_only": {"type": "boolean"},
                "exclude_obsolete": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1},
                "workspace": {"type": "string"},
                "fabricator_hint": {"type": "string"},
                "use_cache": {"type": "boolean"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "component_fetch_datasheet",
        "description": (
            "Securely download and cache an official HTTPS PDF datasheet (`%PDF-` check, SHA-256 digest, size cap, "
            "SSRF protection) by MPN (from local DB) or HTTPS URL."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mpn": {"type": "string"},
                "url": {"type": "string"},
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "component_verify",
        "description": (
            "Deterministically verify a component JSON draft (`file_path`) or catalog entry (`mpn`) against "
            "footprint pads, KiCad symbol pins & names, package pin count, ratings, datasheet SHA-256, and citations "
            "(returns Green / Amber / Red status and findings)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "mpn": {"type": "string"},
                "workspace": {"type": "string"},
                "check_urls": {"type": "boolean"},
            },
        },
    },
    {
        "name": "datasheet_extract",
        "description": (
            "Deterministically locate datasheet sections (pinout, package, abs_max, operating, typical_app, ordering), "
            "extract tables, and parse cited pin candidates from a cached MPN or local PDF datasheet."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mpn": {"type": "string"},
                "pdf_path": {"type": "string"},
                "pages": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "datasheet_render_page",
        "description": (
            "Render a single 1-indexed datasheet PDF page locally to a PNG in the user cache (outside git) "
            "so the calling multimodal agent can visually inspect pinout/package/application figures natively."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mpn": {"type": "string"},
                "pdf_path": {"type": "string"},
                "page": {"type": "integer", "minimum": 1},
                "dpi": {"type": "integer", "minimum": 72, "maximum": 300},
                "workspace": {"type": "string"},
            },
            "required": ["page"],
        },
    },
    {
        "name": "component_review",
        "description": (
            "Generate a discrepancies-first human review bundle (and optional side-by-side HTML page) "
            "comparing extracted pinout and `reference_circuits` against locally rendered datasheet figures."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "mpn": {"type": "string"},
                "pdf_path": {"type": "string"},
                "render_figures": {"type": "boolean"},
                "write_html": {"type": "boolean"},
                "html_out": {"type": "string"},
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "pins",
        "description": "List exact pin numbers, names, and electrical types for a KiCad symbol.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "rebuild": {"type": "boolean"},
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "sch_build",
        "description": "Run Pipeline 1 (netlist.json -> group rules -> SKiDL schematic -> KiCad ERC).",
        "inputSchema": {
            "type": "object",
            "properties": {"workspace": {"type": "string"}},
        },
    },
    {
        "name": "pcb_build",
        "description": "Run Pipeline 2 (placement -> FastRoute -> stitching -> KiCad DRC -> Gerbers/PCBA/STEP).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "fab": {"type": "string", "enum": ["jlcpcb", "jlcpcb-hdi", "pcbway", "oshpark"]},
                "iterations": {"type": "integer"},
                "passes": {"type": "integer"},
                "layout_retries": {"type": "integer"},
                "max_time_sec": {"type": "integer"},
            },
        },
    },
    {
        "name": "build",
        "description": "Run full Pipeline 1 + Pipeline 2 + build_report.md + bringup.md.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "fab": {"type": "string", "enum": ["jlcpcb", "jlcpcb-hdi", "pcbway", "oshpark"]},
                "iterations": {"type": "integer"},
                "passes": {"type": "integer"},
                "layout_retries": {"type": "integer"},
                "max_time_sec": {"type": "integer"},
            },
        },
    },
    {
        "name": "kb_search",
        "description": "Search the curated PCB design knowledge base (rules, thresholds, stackups, SI/EMC, DFM).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1},
            },
            "required": ["query"],
        },
    },
    {
        "name": "kb_show",
        "description": "Retrieve full rule text, numeric thresholds, and source provenance for a KB rule ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rule_id": {"type": "string"},
            },
            "required": ["rule_id"],
        },
    },
    {
        "name": "blocks_search",
        "description": "Search pre-placed, pre-routed KiCad 10 reference circuit blocks (e.g. buck converters) across `data/blocks/` and workspace `libs/blocks/`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "family": {"type": "string"},
                "max_layers": {"type": "integer", "minimum": 1},
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "blocks_show",
        "description": "Retrieve ports, parameters, layout variants, KB rules, and a `netlist.json` snippet for a reference circuit block.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "block_id": {"type": "string"},
                "workspace": {"type": "string"},
            },
            "required": ["block_id"],
        },
    },
    {
        "name": "pcb_check",
        "description": "Run fast pure-Python pre-flight checks on `constraints.json` / `netlist.json` (anchor edge clearances, overlaps, keepouts, edge_flush, density, net_classes).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
            },
        },
    },
    {
        "name": "pcb_inspect",
        "description": "Inspect local pads, vias, tracks, and DRC findings in a `.kicad_pcb` region (replaces ad-hoc pcbnew scripts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "ref": {"type": "string"},
                "x_mm": {"type": "number"},
                "y_mm": {"type": "number"},
                "radius_mm": {"type": "number"},
                "drc": {"type": "boolean"},
            },
        },
    },
]

_TOOL_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "search": _tool_search,
    "component_lookup": _tool_component_lookup,
    "component_fetch_datasheet": _tool_component_fetch_datasheet,
    "component_verify": _tool_component_verify,
    "datasheet_extract": _tool_datasheet_extract,
    "datasheet_render_page": _tool_datasheet_render_page,
    "component_review": _tool_component_review,
    "pins": _tool_pins,
    "sch_build": _tool_sch_build,
    "pcb_build": _tool_pcb_build,
    "build": _tool_build,
    "kb_search": _tool_kb_search,
    "kb_show": _tool_kb_show,
    "blocks_search": _tool_blocks_search,
    "blocks_show": _tool_blocks_show,
    "pcb_check": _tool_pcb_check,
    "pcb_inspect": _tool_pcb_inspect,
}


def handle_mcp_request(request: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP message and return response dict (or `None` for notifications)."""
    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "prompt2gerber", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        tool_name = str(params.get("name", ""))
        tool_args = params.get("arguments") or {}
        handler = _TOOL_HANDLERS.get(tool_name)
        if handler is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }
        try:
            payload = handler(tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_mcp_stdio(
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> None:
    """Run the newline-delimited JSON-RPC 2.0 MCP server over stdio."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr
    if not os.environ.get(MCP_ROOT_ENV_VAR, "").strip():
        err_stream.write(
            f"[prompt2gerber mcp] Notice: {MCP_ROOT_ENV_VAR} is not set; workspace path "
            f"confinement is disabled. Set {MCP_ROOT_ENV_VAR}=<allowed_dir> to restrict "
            "MCP workspace access.\n"
        )
        err_stream.flush()
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        else:
            resp = handle_mcp_request(req)
        if resp is not None:
            out_stream.write(json.dumps(resp) + "\n")
            out_stream.flush()
