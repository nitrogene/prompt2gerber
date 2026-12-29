"""Interactive local web/SVG macro PCB layout editor (`prompt2gerber pcb ui`)."""

from __future__ import annotations

import html
import json
import re
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from prompt2gerber.schemas import BoardConstraints
from prompt2gerber.ui_security import (
    TOKEN_HEADER,
    LocalUiServer,
    new_session_token,
    safe_json_for_script,
    validate_local_post,
)


def _estimate_footprint_size_mm(footprint: str, ref: str) -> tuple[float, float]:
    """Estimate `(width_mm, height_mm)` for macro preview from footprint name or ref."""
    fp = footprint.upper()
    if "HDMI" in fp:
        return (15.0, 11.5)
    if "MICROSD" in fp or "DM3AT" in fp:
        return (14.5, 15.0)
    if "USB_C" in fp or "USB4" in fp or "TYPE-C" in fp:
        return (9.0, 7.5)
    if "TQFP-144" in fp:
        return (22.0, 22.0)
    if "TQFP-44" in fp or "LQFP-44" in fp:
        return (12.0, 12.0)
    if "QFN-56" in fp:
        return (7.5, 7.5)
    if "SOP-32" in fp:
        return (20.5, 13.5)
    match = re.search(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm", fp, re.IGNORECASE)
    if match:
        return (float(match.group(1)), float(match.group(2)))
    if ref.upper().startswith("SW"):
        return (6.0, 4.5)
    if ref.upper().startswith("J"):
        return (10.0, 6.0)
    return (6.0, 6.0)


def _resolve_component_size_mm(
    ref: str,
    comp: dict[str, Any],
    manifest_comps: dict[str, Any],
    manifest_pkgs: dict[str, Any],
) -> tuple[float, float]:
    """Resolve `(width_mm, height_mm)` from `manifest.json` packages or footprint heuristics."""
    fp = str(comp.get("footprint", ""))
    pkg_name = ""
    if isinstance(manifest_comps.get(ref), dict):
        pkg_name = str(manifest_comps[ref].get("package") or "")
    if not pkg_name:
        pkg_name = str(comp.get("package") or "")
    pkg = manifest_pkgs.get(pkg_name) if pkg_name else None
    if not isinstance(pkg, dict):
        pkg = manifest_pkgs.get(ref)
    if isinstance(pkg, dict) and pkg.get("width_mm"):
        h_val = pkg.get("length_mm") or pkg.get("height_mm")
        if h_val:
            return float(pkg["width_mm"]), float(h_val)
    return _estimate_footprint_size_mm(fp, ref)


def load_macro_layout_state(workspace_dir: Path) -> dict[str, Any]:
    """Load `constraints.json`, `netlist.json`, and `manifest.json` into a macro UI state."""
    ws = Path(workspace_dir).resolve()
    constraints_path = ws / "constraints.json"
    if not constraints_path.is_file():
        raise FileNotFoundError(f"Missing constraints.json in {ws}")

    constraints = BoardConstraints.model_validate(
        json.loads(constraints_path.read_text(encoding="utf-8"))
    )

    netlist_data: dict[str, Any] = {}
    netlist_path = ws / "netlist.json"
    if netlist_path.is_file():
        netlist_data = json.loads(netlist_path.read_text(encoding="utf-8"))

    manifest_pkgs: dict[str, Any] = {}
    manifest_comps: dict[str, Any] = {}
    manifest_path = ws / "manifest.json"
    if manifest_path.is_file():
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_pkgs = manifest_data.get("packages", {}) or {}
        manifest_comps = manifest_data.get("components", {}) or {}

    raw_comps = netlist_data.get("components", {})
    comp_map: dict[str, dict[str, Any]] = {}
    if isinstance(raw_comps, dict):
        comp_map = {str(k): v for k, v in raw_comps.items() if isinstance(v, dict)}
    elif isinstance(raw_comps, list):
        comp_map = {
            str(c["ref"]): c for c in raw_comps if isinstance(c, dict) and c.get("ref")
        }

    anchors_out: dict[str, dict[str, Any]] = {}
    for ref, anchor in constraints.anchors.items():
        comp = comp_map.get(ref, {})
        fp = str(comp.get("footprint", ""))
        w_mm, h_mm = _resolve_component_size_mm(ref, comp, manifest_comps, manifest_pkgs)
        is_edge_conn = ref.upper().startswith("J") or any(
            k in fp.upper() for k in ("USB", "HDMI", "SD", "RJ45", "JACK", "JST")
        )
        anchors_out[ref] = {
            "ref": ref,
            "x_mm": anchor.x_mm,
            "y_mm": anchor.y_mm,
            "rot_deg": anchor.rot_deg,
            "side": anchor.side,
            "edge_flush": anchor.edge_flush,
            "width_mm": w_mm,
            "height_mm": h_mm,
            "footprint": fp,
            "label": str(comp.get("value") or comp.get("mpn") or comp.get("role") or ref),
            "is_connector": is_edge_conn,
        }

    available_components: list[dict[str, Any]] = []
    for ref, comp in sorted(comp_map.items()):
        if ref in anchors_out:
            continue
        fp = str(comp.get("footprint", ""))
        w_mm, h_mm = _resolve_component_size_mm(ref, comp, manifest_comps, manifest_pkgs)
        is_edge_conn = ref.upper().startswith("J") or any(
            k in fp.upper() for k in ("USB", "HDMI", "SD", "RJ45", "JACK", "JST")
        )
        available_components.append(
            {
                "ref": ref,
                "label": str(comp.get("value") or comp.get("mpn") or comp.get("role") or ref),
                "footprint": fp,
                "width_mm": w_mm,
                "height_mm": h_mm,
                "is_connector": is_edge_conn,
            }
        )

    comp_count = len(comp_map)
    nets_count = len(netlist_data.get("nets", []))
    recommended_area_mm2 = round(max(400.0, comp_count * 25.0), 1)

    return {
        "project": constraints.project or ws.name,
        "fabricator_profile": constraints.fabricator_profile or "jlcpcb",
        "board": {
            "width_mm": constraints.board.width_mm,
            "height_mm": constraints.board.height_mm,
            "layers": constraints.board.layers,
            "edge_clearance_mm": constraints.board.edge_clearance_mm or 0.5,
            "outline_polygon_mm": constraints.board.outline_polygon_mm or [],
            "mounting_holes": list(constraints.board.mounting_holes),
        },
        "keepout_zones": list(constraints.keepout_zones),
        "anchors": anchors_out,
        "available_components": available_components,
        "stats": {
            "components_count": comp_count,
            "nets_count": nets_count,
            "recommended_min_area_mm2": recommended_area_mm2,
        },
    }


def save_macro_layout_state(workspace_dir: Path, payload: dict[str, Any]) -> Path:
    """Validate and persist edited board dimensions, mounting holes, and anchors."""
    ws = Path(workspace_dir).resolve()
    constraints_path = ws / "constraints.json"
    if not constraints_path.is_file():
        raise FileNotFoundError(f"Missing constraints.json in {ws}")

    raw = json.loads(constraints_path.read_text(encoding="utf-8"))
    board_in = payload.get("board") or {}
    if "width_mm" in board_in:
        raw.setdefault("board", {})["width_mm"] = round(float(board_in["width_mm"]), 3)
    if "height_mm" in board_in:
        raw.setdefault("board", {})["height_mm"] = round(float(board_in["height_mm"]), 3)
    if "mounting_holes" in board_in and isinstance(board_in["mounting_holes"], list):
        raw.setdefault("board", {})["mounting_holes"] = board_in["mounting_holes"]

    if "anchors" in payload and isinstance(payload["anchors"], dict):
        anchors_in = payload["anchors"]
        new_anchors: dict[str, dict[str, Any]] = {}
        existing_anchors = raw.get("anchors") or {}
        for ref, a in anchors_in.items():
            if not isinstance(a, dict):
                continue
            target = dict(existing_anchors.get(ref, {}))
            target["x_mm"] = round(float(a["x_mm"]), 3)
            target["y_mm"] = round(float(a["y_mm"]), 3)
            target["rot_deg"] = round(float(a.get("rot_deg", 0.0)), 1)
            if "side" in a:
                target["side"] = str(a["side"])
            if "edge_flush" in a and a["edge_flush"] is not None:
                target["edge_flush"] = a["edge_flush"]
            else:
                target.pop("edge_flush", None)
            new_anchors[ref] = target
        raw["anchors"] = new_anchors

    validated = BoardConstraints.model_validate(raw)
    constraints_path.write_text(
        json.dumps(validated.model_dump(mode="json", by_alias=True, exclude_none=True), indent=2)
        + "\n",
        encoding="utf-8",
    )
    return constraints_path


def render_macro_ui_html(state: dict[str, Any], *, session_token: str = "") -> str:
    """Render a self-contained HTML5 + interactive SVG macro PCB layout editor."""
    state_json = safe_json_for_script(state)
    token_json = safe_json_for_script(session_token)
    safe_project = html.escape(str(state["project"]))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>prompt2gerber — Macro PCB Layout ({safe_project})</title>
  <style>
    :root {{
      --bg: #0f172a; --panel: #1e293b; --border: #334155;
      --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
      --ok: #22c55e; --warn: #f59e0b; --err: #ef4444;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: system-ui, -apple-system, sans-serif;
      background: var(--bg); color: var(--text);
      display: grid; grid-template-columns: 1fr 340px; height: 100vh;
    }}
    #canvas-wrap {{
      display: flex; flex-direction: column; padding: 16px; overflow: hidden;
    }}
    header {{
      display: flex; justify-content: space-between; align-items: center;
      margin-bottom: 10px;
    }}
    header h1 {{ font-size: 16px; margin: 0; }}
    header .meta {{ font-size: 12px; color: var(--muted); }}
    svg {{
      flex: 1; width: 100%; height: 100%; background: #0b1120;
      border: 1px solid var(--border); border-radius: 8px; user-select: none;
    }}
    aside {{
      background: var(--panel); border-left: 1px solid var(--border);
      padding: 16px; overflow-y: auto; display: flex; flex-direction: column; gap: 14px;
    }}
    .card {{
      border: 1px solid var(--border); border-radius: 8px; padding: 12px;
      background: rgba(15, 23, 42, 0.45);
    }}
    .card h2 {{ font-size: 13px; margin: 0 0 8px 0; color: var(--accent); text-transform: uppercase; letter-spacing: 0.04em; }}
    label {{ display: flex; justify-content: space-between; align-items: center; font-size: 13px; margin: 6px 0; gap: 8px; }}
    input[type="number"], select {{
      padding: 4px 6px; border-radius: 4px;
      border: 1px solid var(--border); background: var(--bg); color: var(--text);
    }}
    input[type="number"] {{ width: 92px; }}
    select {{ width: 100%; font-size: 12px; }}
    .bom-list {{ max-height: 150px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }}
    .bom-item {{
      display: flex; justify-content: space-between; align-items: center;
      padding: 4px 6px; border-radius: 4px; font-size: 12px; cursor: pointer;
      border: 1px solid transparent; background: rgba(30, 41, 59, 0.7);
    }}
    .bom-item.active {{ border-color: var(--accent); background: rgba(56, 189, 248, 0.15); }}
    .btn-row {{ display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }}
    button {{
      padding: 6px 10px; border-radius: 6px; border: 1px solid var(--border);
      background: #334155; color: var(--text); cursor: pointer; font-size: 12px;
    }}
    button:hover {{ border-color: var(--accent); }}
    button.primary {{ background: #0284c7; border-color: #0284c7; font-weight: 600; }}
    button.success {{ background: #16a34a; border-color: #16a34a; font-weight: 600; }}
    button.danger {{ background: #991b1b; border-color: #991b1b; }}
    .banner {{ font-size: 12px; padding: 8px 10px; border-radius: 6px; margin-top: 6px; }}
    .banner.warn {{ background: rgba(245, 158, 11, 0.15); border: 1px solid var(--warn); color: #fde68a; }}
    .banner.ok {{ background: rgba(34, 197, 94, 0.15); border: 1px solid var(--ok); color: #bbf7d0; }}
    .hint {{ font-size: 12px; color: var(--muted); line-height: 1.4; }}
  </style>
</head>
<body>
  <div id="canvas-wrap">
    <header>
      <div>
        <h1 id="title"></h1>
        <div class="meta" id="meta"></div>
      </div>
      <div class="btn-row" style="margin:0;">
        <button class="primary" onclick="saveState(false)">Save constraints.json</button>
        <button class="success" onclick="saveState(true)">Save &amp; Continue</button>
      </div>
    </header>
    <svg id="board-svg"></svg>
  </div>
  <aside>
    <div class="card">
      <h2>Board &amp; Holes</h2>
      <label>Width (mm) <input id="board-w" type="number" step="0.5" min="15" /></label>
      <label>Height (mm) <input id="board-h" type="number" step="0.5" min="15" /></label>
      <div class="btn-row">
        <button onclick="addCornerHoles(3.2, 6.0)">4x M3 Corners</button>
        <button onclick="addCornerHoles(2.7, 5.0)">4x M2.5 Corners</button>
        <button class="danger" onclick="clearHoles()">Clear Holes</button>
      </div>
      <div id="area-banner"></div>
    </div>
    <div class="card" id="sel-card">
      <h2>Selected Anchor</h2>
      <div id="sel-empty" class="hint">Click a connector, button, or IC on the board to drag, rotate, or snap it to an edge.</div>
      <div id="sel-body" style="display:none;">
        <div style="font-weight:600; font-size:14px;" id="sel-name"></div>
        <div class="hint" id="sel-fp"></div>
        <label>X (mm) <input id="sel-x" type="number" step="0.5" /></label>
        <label>Y (mm) <input id="sel-y" type="number" step="0.5" /></label>
        <label>Rotation (°) <input id="sel-rot" type="number" step="90" /></label>
        <div class="btn-row">
          <button onclick="rotateSelected(90)">Rotate +90°</button>
          <button onclick="snapEdge('top')">Snap Top</button>
          <button onclick="snapEdge('bottom')">Snap Bottom</button>
          <button onclick="snapEdge('left')">Snap Left</button>
          <button onclick="snapEdge('right')">Snap Right</button>
          <button class="danger" onclick="unfixSelected()">Unfix</button>
        </div>
      </div>
    </div>
    <div class="card">
      <h2>Fixed Components</h2>
      <div id="bom-list" class="bom-list"></div>
      <div style="display:flex; gap:6px; align-items:center;">
        <select id="add-comp-select"></select>
        <button class="primary" onclick="fixSelectedDropdown()">Fix</button>
      </div>
    </div>
    <div class="card">
      <h2>Status</h2>
      <div id="status-msg" class="hint">Drag any component or mounting hole directly on the SVG canvas.</div>
    </div>
  </aside>
  <script>
    const state = {state_json};
    const SESSION_TOKEN = {token_json};
    const svg = document.getElementById('board-svg');
    let selected = null;
    let dragTarget = null;
    let dragOffset = {{ x: 0, y: 0 }};
    let viewBoxOrigin = {{ x: -12, y: -12, w: 124, h: 99 }};

    function esc(s) {{
      return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
    }}

    function effSize(a) {{
      const rot = ((Math.round(a.rot_deg) % 360) + 360) % 360;
      const swap = (rot === 90 || rot === 270);
      return {{ w: swap ? a.height_mm : a.width_mm, h: swap ? a.width_mm : a.height_mm }};
    }}

    function render() {{
      const bw = state.board.width_mm, bh = state.board.height_mm;
      document.getElementById('title').textContent = `${{state.project}} — Macro PCB Layout`;
      document.getElementById('meta').textContent =
        `${{bw}} × ${{bh}} mm · ${{state.board.layers}} layers · ${{state.fabricator_profile}} · ${{state.stats.components_count}} parts / ${{state.stats.nets_count}} nets`;
      document.getElementById('board-w').value = bw;
      document.getElementById('board-h').value = bh;

      const area = bw * bh;
      const banner = document.getElementById('area-banner');
      if (area < state.stats.recommended_min_area_mm2) {{
        banner.className = 'banner warn';
        banner.textContent = `Tight area (${{area.toFixed(0)}} mm² < ~${{state.stats.recommended_min_area_mm2.toFixed(0)}} mm² recommended for ${{state.stats.components_count}} parts).`;
      }} else {{
        banner.className = 'banner ok';
        banner.textContent = `Board area OK (${{area.toFixed(0)}} mm²).`;
      }}

      const pad = 14;
      viewBoxOrigin = {{ x: -pad, y: -pad, w: bw + pad * 2, h: bh + pad * 2 }};
      svg.setAttribute('viewBox', `${{viewBoxOrigin.x}} ${{viewBoxOrigin.y}} ${{viewBoxOrigin.w}} ${{viewBoxOrigin.h}}`);

      let html = '';
      // PCB body
      if (state.board.outline_polygon_mm && state.board.outline_polygon_mm.length >= 3) {{
        const pts = state.board.outline_polygon_mm.map(p => `${{p[0]}},${{p[1]}}`).join(' ');
        html += `<polygon points="${{pts}}" fill="#14532d" stroke="#4ade80" stroke-width="0.4" />`;
      }} else {{
        html += `<rect x="0" y="0" width="${{bw}}" height="${{bh}}" rx="1" fill="#14532d" stroke="#4ade80" stroke-width="0.4" />`;
      }}
      // Edge clearance guide
      const ec = state.board.edge_clearance_mm || 0.5;
      html += `<rect x="${{ec}}" y="${{ec}}" width="${{Math.max(1, bw - 2*ec)}}" height="${{Math.max(1, bh - 2*ec)}}" fill="none" stroke="#22c55e" stroke-dasharray="1.5 1.5" stroke-width="0.2" opacity="0.6" />`;

      // Mounting holes
      (state.board.mounting_holes || []).forEach((h, idx) => {{
        const d = (h.drill_mm || 3.2) / 2;
        const p = (h.pad_mm || (d * 2 + 2.4)) / 2;
        html += `<g class="hole" data-hole="${{idx}}" style="cursor:grab;">
          <circle cx="${{h.x_mm}}" cy="${{h.y_mm}}" r="${{p}}" fill="#ca8a04" opacity="0.85" />
          <circle cx="${{h.x_mm}}" cy="${{h.y_mm}}" r="${{d}}" fill="#0b1120" stroke="#facc15" stroke-width="0.25" />
          <text x="${{h.x_mm}}" y="${{h.y_mm + p + 2.2}}" font-size="2.2" fill="#fde047" text-anchor="middle">M</text>
        </g>`;
      }});

      // Anchors
      Object.values(state.anchors).forEach(a => {{
        const sz = effSize(a);
        const x0 = a.x_mm - sz.w / 2, y0 = a.y_mm - sz.h / 2;
        const isSel = selected === a.ref;
        const fill = a.is_connector ? '#475569' : '#1e293b';
        const stroke = isSel ? '#38bdf8' : (a.is_connector ? '#cbd5e1' : '#94a3b8');
        let arrow = '';
        if (a.is_connector) {{
          // Outward mating indicator following KiCad component rotation (0=bottom/+Y, 90=right, 180=top, 270=left)
          const rad = (a.rot_deg || 0) * Math.PI / 180;
          const ux = Math.sin(rad);
          const uy = Math.cos(rad);
          const halfSpan = (Math.abs(ux) * sz.w + Math.abs(uy) * sz.h) / 2;
          const ax1 = a.x_mm + ux * Math.max(1.5, halfSpan - 1.0);
          const ay1 = a.y_mm + uy * Math.max(1.5, halfSpan - 1.0);
          const ax2 = a.x_mm + ux * (halfSpan + 3.2);
          const ay2 = a.y_mm + uy * (halfSpan + 3.2);
          arrow = `<line x1="${{ax1}}" y1="${{ay1}}" x2="${{ax2}}" y2="${{ay2}}" stroke="#38bdf8" stroke-width="0.6" marker-end="url(#arrow)" />`;
        }}
        html += `<g data-ref="${{esc(a.ref)}}" style="cursor:grab;">
          <rect x="${{x0}}" y="${{y0}}" width="${{sz.w}}" height="${{sz.h}}" rx="0.5" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{isSel ? 0.6 : 0.3}}" opacity="0.92" />
          ${{arrow}}
          <text x="${{a.x_mm}}" y="${{a.y_mm + 0.8}}" font-size="2.4" fill="#f8fafc" text-anchor="middle" font-weight="600">${{esc(a.ref)}}</text>
        </g>`;
      }});

      svg.innerHTML = `<defs><marker id="arrow" markerWidth="4" markerHeight="4" refX="2" refY="2" orient="auto"><path d="M0,0 L4,2 L0,4 Z" fill="#38bdf8" /></marker></defs>` + html;
      updateSelPanel();
      renderBomPanel();
    }}

    function renderBomPanel() {{
      const list = document.getElementById('bom-list');
      list.innerHTML = '';
      Object.values(state.anchors).sort((a, b) => a.ref.localeCompare(b.ref)).forEach(a => {{
        const div = document.createElement('div');
        div.className = 'bom-item' + (selected === a.ref ? ' active' : '');
        div.innerHTML = `<span><strong>${{esc(a.ref)}}</strong> · ${{esc(a.label)}}</span><span style="color:var(--muted);">${{a.width_mm}}×${{a.height_mm}}</span>`;
        div.onclick = () => {{ selected = a.ref; render(); }};
        list.appendChild(div);
      }});
      const sel = document.getElementById('add-comp-select');
      sel.innerHTML = '';
      (state.available_components || []).sort((a, b) => a.ref.localeCompare(b.ref)).forEach(c => {{
        const opt = document.createElement('option');
        opt.value = c.ref;
        opt.textContent = `${{c.ref}} — ${{c.label}}`;
        sel.appendChild(opt);
      }});
    }}

    function fixSelectedDropdown() {{
      const sel = document.getElementById('add-comp-select');
      const ref = sel.value;
      if (!ref) return;
      const idx = (state.available_components || []).findIndex(c => c.ref === ref);
      if (idx === -1) return;
      const comp = state.available_components.splice(idx, 1)[0];
      state.anchors[ref] = {{
        ref: comp.ref,
        x_mm: Math.round(state.board.width_mm / 2),
        y_mm: Math.round(state.board.height_mm / 2),
        rot_deg: 0,
        side: 'top',
        edge_flush: null,
        width_mm: comp.width_mm,
        height_mm: comp.height_mm,
        footprint: comp.footprint,
        label: comp.label,
        is_connector: comp.is_connector,
      }};
      selected = ref;
      render();
    }}

    function unfixSelected() {{
      if (!selected || !state.anchors[selected]) return;
      const a = state.anchors[selected];
      delete state.anchors[selected];
      state.available_components = state.available_components || [];
      state.available_components.push({{
        ref: a.ref,
        label: a.label,
        footprint: a.footprint,
        width_mm: a.width_mm,
        height_mm: a.height_mm,
        is_connector: a.is_connector,
      }});
      selected = null;
      render();
    }}

    function updateSelPanel() {{
      const empty = document.getElementById('sel-empty');
      const body = document.getElementById('sel-body');
      if (!selected || !state.anchors[selected]) {{
        empty.style.display = 'block'; body.style.display = 'none'; return;
      }}
      empty.style.display = 'none'; body.style.display = 'block';
      const a = state.anchors[selected];
      document.getElementById('sel-name').textContent = `${{a.ref}} (${{a.label}})`;
      document.getElementById('sel-fp').textContent = a.footprint;
      document.getElementById('sel-x').value = a.x_mm;
      document.getElementById('sel-y').value = a.y_mm;
      document.getElementById('sel-rot').value = a.rot_deg;
    }}

    function svgPoint(evt) {{
      const rect = svg.getBoundingClientRect();
      return {{
        x: viewBoxOrigin.x + ((evt.clientX - rect.left) / rect.width) * viewBoxOrigin.w,
        y: viewBoxOrigin.y + ((evt.clientY - rect.top) / rect.height) * viewBoxOrigin.h,
      }};
    }}

    svg.addEventListener('mousedown', (e) => {{
      const gRef = e.target.closest('[data-ref]');
      const gHole = e.target.closest('[data-hole]');
      const pt = svgPoint(e);
      if (gRef) {{
        selected = gRef.getAttribute('data-ref');
        const a = state.anchors[selected];
        dragTarget = {{ kind: 'anchor', ref: selected }};
        dragOffset = {{ x: pt.x - a.x_mm, y: pt.y - a.y_mm }};
        render();
      }} else if (gHole) {{
        const idx = parseInt(gHole.getAttribute('data-hole'), 10);
        const h = state.board.mounting_holes[idx];
        dragTarget = {{ kind: 'hole', idx }};
        dragOffset = {{ x: pt.x - h.x_mm, y: pt.y - h.y_mm }};
      }}
    }});

    window.addEventListener('mousemove', (e) => {{
      if (!dragTarget) return;
      const pt = svgPoint(e);
      const nx = Math.round((pt.x - dragOffset.x) * 2) / 2;
      const ny = Math.round((pt.y - dragOffset.y) * 2) / 2;
      if (dragTarget.kind === 'anchor') {{
        state.anchors[dragTarget.ref].x_mm = nx;
        state.anchors[dragTarget.ref].y_mm = ny;
      }} else if (dragTarget.kind === 'hole') {{
        state.board.mounting_holes[dragTarget.idx].x_mm = nx;
        state.board.mounting_holes[dragTarget.idx].y_mm = ny;
      }}
      render();
    }});

    window.addEventListener('mouseup', () => {{ dragTarget = null; }});

    document.getElementById('board-w').addEventListener('change', (e) => {{
      state.board.width_mm = Math.max(15, parseFloat(e.target.value) || 40); render();
    }});
    document.getElementById('board-h').addEventListener('change', (e) => {{
      state.board.height_mm = Math.max(15, parseFloat(e.target.value) || 30); render();
    }});
    document.getElementById('sel-x').addEventListener('change', (e) => {{
      if (selected) {{ state.anchors[selected].x_mm = parseFloat(e.target.value) || 0; render(); }}
    }});
    document.getElementById('sel-y').addEventListener('change', (e) => {{
      if (selected) {{ state.anchors[selected].y_mm = parseFloat(e.target.value) || 0; render(); }}
    }});
    document.getElementById('sel-rot').addEventListener('change', (e) => {{
      if (selected) {{ state.anchors[selected].rot_deg = parseFloat(e.target.value) || 0; render(); }}
    }});

    function rotateSelected(deg) {{
      if (!selected) return;
      state.anchors[selected].rot_deg = (state.anchors[selected].rot_deg + deg) % 360;
      render();
    }}

    function snapEdge(edge) {{
      if (!selected) return;
      const a = state.anchors[selected];
      const bw = state.board.width_mm, bh = state.board.height_mm;
      if (edge === 'top') {{ a.rot_deg = 180; a.y_mm = Math.round((effSize(a).h / 2 - 0.5) * 2) / 2; }}
      if (edge === 'bottom') {{ a.rot_deg = 0; a.y_mm = Math.round((bh - effSize(a).h / 2 + 0.5) * 2) / 2; }}
      if (edge === 'left') {{ a.rot_deg = 270; a.x_mm = Math.round((effSize(a).w / 2 - 0.5) * 2) / 2; }}
      if (edge === 'right') {{ a.rot_deg = 90; a.x_mm = Math.round((bw - effSize(a).w / 2 + 0.5) * 2) / 2; }}
      a.edge_flush = edge;
      render();
    }}

    function addCornerHoles(drill, pad) {{
      const bw = state.board.width_mm, bh = state.board.height_mm, m = 4.0;
      state.board.mounting_holes = [
        {{ x_mm: m, y_mm: m, diameter_mm: pad, drill_mm: drill, pad_mm: pad }},
        {{ x_mm: bw - m, y_mm: m, diameter_mm: pad, drill_mm: drill, pad_mm: pad }},
        {{ x_mm: m, y_mm: bh - m, diameter_mm: pad, drill_mm: drill, pad_mm: pad }},
        {{ x_mm: bw - m, y_mm: bh - m, diameter_mm: pad, drill_mm: drill, pad_mm: pad }},
      ];
      render();
    }}

    function clearHoles() {{ state.board.mounting_holes = []; render(); }}

    async function saveState(closeAfter) {{
      const endpoint = closeAfter ? '/api/done' : '/api/save';
      const resp = await fetch(endpoint, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json', '{TOKEN_HEADER}': SESSION_TOKEN }},
        body: JSON.stringify({{ board: state.board, anchors: state.anchors }}),
      }});
      const res = await resp.json();
      const msg = document.getElementById('status-msg');
      msg.textContent = res.ok
        ? (closeAfter ? 'Saved constraints.json. You can close this tab and return to your terminal.' : 'Saved constraints.json!')
        : ('Error: ' + res.error);
    }}

    render();
  </script>
</body>
</html>
"""


def launch_macro_ui(
    workspace_dir: Path,
    port: int = 0,
    open_browser: bool = True,
    block: bool = True,
) -> tuple[str, LocalUiServer]:
    """Start the local interactive macro PCB layout web UI."""
    ws = Path(workspace_dir).resolve()
    done_event = threading.Event()
    session_token = new_session_token()
    bound_host = "127.0.0.1"

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, code: int, data: dict[str, Any]) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            if path == "/api/state":
                try:
                    self._send_json(HTTPStatus.OK, load_macro_layout_state(ws))
                except Exception as exc:  # noqa: BLE001
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            try:
                page_bytes = render_macro_ui_html(
                    load_macro_layout_state(ws), session_token=session_token
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page_bytes)))
                self.end_headers()
                self.wfile.write(page_bytes)
            except Exception as exc:  # noqa: BLE001
                err_html = f"<html><body><h1>Error loading PCB UI</h1><pre>{html.escape(str(exc))}</pre></body></html>".encode()
                self.send_response(HTTPStatus.INTERNAL_SERVER_ERROR)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(err_html)))
                self.end_headers()
                self.wfile.write(err_html)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path not in ("/api/save", "/api/done"):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
                return
            ok, status, err_msg, raw_bytes = validate_local_post(
                self,
                bound_host=bound_host,
                bound_port=server.server_port,
                session_token=session_token,
                require_json=True,
            )
            if not ok:
                self._send_json(status, {"ok": False, "error": err_msg})
                return
            try:
                payload = json.loads(raw_bytes.decode("utf-8"))
                save_macro_layout_state(ws, payload)
                self._send_json(HTTPStatus.OK, {"ok": True})
                if path == "/api/done":
                    done_event.set()
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

    server = LocalUiServer((bound_host, port), _Handler)
    server.session_token = session_token
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    if open_browser:
        webbrowser.open(url)

    if not block:
        return url, server

    print(f"Macro PCB layout UI listening at {url}", flush=True)
    try:
        while not done_event.wait(timeout=0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return url, server
