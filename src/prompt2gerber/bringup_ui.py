"""Interactive local web/SVG hardware bring-up assistant (`prompt2gerber bringup ui`)."""

from __future__ import annotations

import html
import json
import logging
import math
import re
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from prompt2gerber.bringup import build_bringup_plan
from prompt2gerber.schemas import BoardConstraints, Netlist
from prompt2gerber.ui_security import (
    TOKEN_HEADER,
    LocalUiServer,
    new_session_token,
    safe_json_for_script,
    validate_local_post,
)

logger = logging.getLogger("prompt2gerber.bringup_ui")

_FP_LAYER_RE = re.compile(r'\(layer\s+"([^"]+)"\)')
_FP_AT_RE = re.compile(r"\(at\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)(?:\s+([-+]?\d+(?:\.\d+)?))?\)")
_FP_REF_RE = re.compile(r'\(property\s+"Reference"\s+"([^"]+)"')
_FP_PAD_HEAD_RE = re.compile(r'\(pad\s+"?([^"\s)]+)"?\s+(?:smd|thru_hole|np_thru_hole|connect)\s+\w+')
_SIZE_RE = re.compile(r"\(size\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\)")


def _extract_sexp_block(text: str, start: int) -> tuple[str, int]:
    """Return `(block, end_index)` for the balanced S-expression starting at `start`."""
    depth = 0
    in_str = False
    escaped = False
    n = len(text)
    for i in range(start, n):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start : i + 1], i + 1
    return text[start:], n


def _split_top_level_footprints(pcb_text: str) -> list[str]:
    """Extract top-level `(footprint ...)` S-expression blocks independent of indentation."""
    blocks: list[str] = []
    depth = 0
    in_str = False
    escaped = False
    i = 0
    n = len(pcb_text)
    while i < n:
        ch = pcb_text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            if depth == 1 and pcb_text.startswith("(footprint", i):
                nxt = i + 10
                if nxt < n and pcb_text[nxt] in (" ", "\t", "\n", "\r"):
                    block, end = _extract_sexp_block(pcb_text, i)
                    blocks.append(block)
                    i = end
                    continue
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        i += 1
    return blocks


def _parse_pcb_geometry(pcb_path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Parse component boxes and pad world coordinates from a `.kicad_pcb` in pure Python."""
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    components: list[dict[str, Any]] = []
    pad_lookup: dict[str, dict[str, Any]] = {}

    fp_blocks = _split_top_level_footprints(text)
    if not fp_blocks and len(text.strip()) > 100:
        logger.warning("Parsed 0 footprints from non-empty PCB file: %s", pcb_path)

    for block in fp_blocks:
        m_ref = _FP_REF_RE.search(block)
        m_layer = _FP_LAYER_RE.search(block[:400])
        m_at = _FP_AT_RE.search(block[:400])
        if not m_ref or not m_at:
            continue
        ref = m_ref.group(1)
        layer = m_layer.group(1) if m_layer else "F.Cu"
        side = "bottom" if layer.startswith("B.") else "top"
        fx = float(m_at.group(1))
        fy = float(m_at.group(2))
        frot = float(m_at.group(3)) if m_at.group(3) else 0.0
        rad = math.radians(frot)
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        xs: list[float] = []
        ys: list[float] = []
        pads_out: list[dict[str, Any]] = []
        for pm in _FP_PAD_HEAD_RE.finditer(block):
            pnum = pm.group(1)
            pad_block, _ = _extract_sexp_block(block, pm.start())
            pa = _FP_AT_RE.search(pad_block)
            ps = _SIZE_RE.search(pad_block)
            if not pa or not ps:
                continue
            rx, ry = float(pa.group(1)), float(pa.group(2))
            raw_pw, raw_ph = float(ps.group(1)), float(ps.group(2))
            # KiCad `.kicad_pcb` stores absolute pad angle in `(at x y rot)` when present.
            pad_rot = float(pa.group(3)) if pa.group(3) is not None else frot
            prad = math.radians(pad_rot)
            pcos, psin = abs(math.cos(prad)), abs(math.sin(prad))
            pw = raw_pw * pcos + raw_ph * psin
            ph = raw_pw * psin + raw_ph * pcos
            # KiCad footprint rotation transforms local +Y upward/CCW.
            wx = fx + (rx * cos_a + ry * sin_a)
            wy = fy + (-rx * sin_a + ry * cos_a)
            xs.extend([wx - pw / 2.0, wx + pw / 2.0])
            ys.extend([wy - ph / 2.0, wy + ph / 2.0])
            pad_entry = {
                "x": round(wx, 3),
                "y": round(wy, 3),
                "w": round(pw, 3),
                "h": round(ph, 3),
                "side": side,
                "pin": pnum,
            }
            pads_out.append(pad_entry)
            pad_lookup[f"{ref}.{pnum}"] = pad_entry

        if xs and ys:
            bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)
        else:
            bx0, by0, bx1, by1 = fx - 1.5, fy - 1.5, fx + 1.5, fy + 1.5

        pad_lookup.setdefault(
            ref,
            {"x": round(fx, 3), "y": round(fy, 3), "w": 1.2, "h": 1.2, "side": side, "pin": None},
        )
        components.append(
            {
                "ref": ref,
                "side": side,
                "x": round(fx, 3),
                "y": round(fy, 3),
                "bbox": [round(bx0, 3), round(by0, 3), round(bx1, 3), round(by1, 3)],
                "pads": pads_out,
            }
        )

    return components, pad_lookup


def load_bringup_state(workspace_dir: Path) -> dict[str, Any]:
    """Load `docs/bringup.json` (or build on the fly), PCB geometry, and saved results."""
    ws = Path(workspace_dir).resolve()
    netlist_path = ws / "netlist.json"
    constraints_path = ws / "constraints.json"
    if not netlist_path.is_file():
        raise FileNotFoundError(f"Missing netlist.json in {ws}")

    netlist = Netlist.model_validate(json.loads(netlist_path.read_text(encoding="utf-8")))
    constraints = (
        BoardConstraints.model_validate(json.loads(constraints_path.read_text(encoding="utf-8")))
        if constraints_path.is_file()
        else None
    )

    bringup_json = ws / "docs" / "bringup.json"
    if bringup_json.is_file():
        plan = json.loads(bringup_json.read_text(encoding="utf-8"))
    else:
        plan = build_bringup_plan(netlist, constraints)

    project_name = netlist.project or ws.name
    pcb_file = ws / f"{project_name}.kicad_pcb"
    if not pcb_file.is_file():
        matches = list(ws.glob("*.kicad_pcb"))
        pcb_file = matches[0] if matches else pcb_file

    components: list[dict[str, Any]] = []
    pad_lookup: dict[str, dict[str, Any]] = {}
    if pcb_file.is_file():
        components, pad_lookup = _parse_pcb_geometry(pcb_file)
    elif constraints is not None:
        for ref, anc in sorted(constraints.anchors.items()):
            pad_lookup[ref] = {
                "x": anc.x_mm,
                "y": anc.y_mm,
                "w": 2.0,
                "h": 2.0,
                "side": anc.side,
                "pin": None,
            }
            components.append(
                {
                    "ref": ref,
                    "side": anc.side,
                    "x": anc.x_mm,
                    "y": anc.y_mm,
                    "bbox": [anc.x_mm - 2.0, anc.y_mm - 2.0, anc.x_mm + 2.0, anc.y_mm + 2.0],
                    "pads": [],
                }
            )

    # Enrich each step's probe_pos / probe_neg with resolved coordinates & side.
    for step in plan.get("steps", []):
        for key in ("probe_pos", "probe_neg"):
            probe = step.get(key)
            if not isinstance(probe, dict):
                continue
            ref = str(probe.get("ref") or "")
            pin = probe.get("pin")
            hit = None
            if ref and pin is not None:
                hit = pad_lookup.get(f"{ref}.{pin}")
            if hit is None and ref:
                hit = pad_lookup.get(ref)
            if hit is not None:
                probe["x_mm"] = hit["x"]
                probe["y_mm"] = hit["y"]
                probe["side"] = hit["side"]

    results_path = ws / "docs" / "bringup_results.json"
    results: dict[str, Any] = {}
    if results_path.is_file():
        try:
            loaded = json.loads(results_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                results = loaded
        except json.JSONDecodeError:
            results = {}

    width_mm = constraints.board.width_mm if constraints is not None else 60.0
    height_mm = constraints.board.height_mm if constraints is not None else 40.0
    outline = constraints.board.outline_polygon_mm if constraints is not None else None
    holes = constraints.board.mounting_holes if constraints is not None else []

    return {
        "project": project_name,
        "board": {
            "width_mm": width_mm,
            "height_mm": height_mm,
            "outline_polygon_mm": outline,
            "mounting_holes": holes,
        },
        "components": components,
        "steps": plan.get("steps", []),
        "results": results,
    }


def save_bringup_results(workspace_dir: Path, results: dict[str, Any]) -> Path:
    """Persist bench test results (`PASS/FAIL/SKIP`, measured values, notes)."""
    docs_dir = Path(workspace_dir) / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    out = docs_dir / "bringup_results.json"
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return out


def render_bringup_html(state: dict[str, Any], *, session_token: str = "") -> str:
    """Render self-contained HTML + interactive SVG bring-up workbench UI."""
    payload = safe_json_for_script(state)
    token_json = safe_json_for_script(session_token)
    title = html.escape(str(state.get("project", "PCB")))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Bring-Up Assistant — {title}</title>
<style>
  :root {{
    --bg: #0f172a; --panel: #111827; --card: #1e293b; --border: #334155;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --pass: #22c55e; --fail: #ef4444; --skip: #f59e0b;
    --probe-pos: #ef4444; --probe-neg: #22d3ee;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; height: 100vh; display: flex; flex-direction: column;
    font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text);
  }}
  header {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border);
  }}
  header h1 {{ margin: 0; font-size: 16px; }}
  .stats {{ display: flex; gap: 12px; font-size: 13px; color: var(--muted); }}
  .main {{ flex: 1; display: grid; grid-template-columns: 1.15fr 1fr; min-height: 0; }}
  .left {{
    display: flex; flex-direction: column; border-right: 1px solid var(--border);
    background: #090d16; min-height: 0;
  }}
  .toolbar {{
    display: flex; align-items: center; gap: 8px; padding: 8px 12px;
    background: var(--panel); border-bottom: 1px solid var(--border); flex-wrap: wrap;
  }}
  button {{
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer;
  }}
  button.active {{ background: var(--accent); color: #0f172a; border-color: var(--accent); font-weight: 600; }}
  .badge {{ font-size: 11px; padding: 3px 8px; border-radius: 999px; background: var(--card); border: 1px solid var(--border); }}
  .badge.warn {{ background: #78350f; border-color: #f59e0b; color: #fde68a; }}
  svg {{ flex: 1; width: 100%; height: 100%; cursor: grab; user-select: none; }}
  svg:active {{ cursor: grabbing; }}
  .right {{ overflow-y: auto; padding: 12px 16px; background: var(--panel); }}
  .phase-hdr {{
    margin: 14px 0 6px; font-size: 12px; text-transform: uppercase; letter-spacing: .06em;
    color: var(--accent); display: flex; align-items: center; gap: 8px;
  }}
  .safety-banner {{
    background: #7f1d1d; border: 1px solid #ef4444; color: #fecaca;
    padding: 8px 10px; border-radius: 6px; font-size: 12px; margin-bottom: 8px;
  }}
  .step {{
    background: var(--card); border: 1px solid var(--border); border-radius: 8px;
    padding: 8px 10px; margin-bottom: 8px; cursor: pointer;
  }}
  .step.selected {{ border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }}
  .step.pass {{ border-left: 4px solid var(--pass); }}
  .step.fail {{ border-left: 4px solid var(--fail); }}
  .step.skip {{ border-left: 4px solid var(--skip); }}
  .step-title {{ font-size: 13px; font-weight: 600; margin-bottom: 3px; }}
  .step-meta {{ font-size: 12px; color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; }}
  .probe-pos {{ color: #fca5a5; font-weight: 600; }}
  .probe-neg {{ color: #67e8f9; font-weight: 600; }}
  .controls {{ display: flex; gap: 6px; margin-top: 8px; align-items: center; flex-wrap: wrap; }}
  .controls button.p-on {{ background: var(--pass); color: #052e16; border-color: var(--pass); font-weight: 600; }}
  .controls button.f-on {{ background: var(--fail); color: #fff; border-color: var(--fail); font-weight: 600; }}
  .controls button.s-on {{ background: var(--skip); color: #1c1917; border-color: var(--skip); font-weight: 600; }}
  input[type=text] {{
    background: #0f172a; color: var(--text); border: 1px solid var(--border);
    border-radius: 5px; padding: 4px 7px; font-size: 12px; width: 110px;
  }}
  input.note {{ flex: 1; min-width: 120px; }}
  @keyframes pulse {{ 0% {{ r: 2.2; opacity: 1; }} 100% {{ r: 5.5; opacity: 0.15; }} }}
  .pulse {{ animation: pulse 1.2s ease-out infinite; }}
</style>
</head>
<body>
<header>
  <h1>Bring-Up Assistant — {title}</h1>
  <div class="stats" id="stats"></div>
</header>
<div class="main">
  <div class="left">
    <div class="toolbar">
      <button id="btnTop" class="active">Top (F.Cu)</button>
      <button id="btnBot">Bottom (B.Cu mirrored)</button>
      <button id="btnReset">Reset View</button>
      <span class="badge" id="sideBadge">Side: Top</span>
      <span class="badge warn" id="crossBadge" style="display:none;">Probes on opposite sides!</span>
    </div>
    <svg id="pcbSvg"></svg>
  </div>
  <div class="right" id="stepList"></div>
</div>
<script>
const STATE = {payload};
const SESSION_TOKEN = {token_json};
let activeSide = 'top';
let selectedId = STATE.steps.length ? STATE.steps[0].id : null;
let view = {{ x: -4, y: -4, w: STATE.board.width_mm + 8, h: STATE.board.height_mm + 8 }};
let drag = null;

function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function mapX(x) {{
  return activeSide === 'bottom' ? (STATE.board.width_mm - x) : x;
}}

function updateStats() {{
  const total = STATE.steps.length;
  let p = 0, f = 0, s = 0;
  for (const st of STATE.steps) {{
    const r = STATE.results[st.id];
    if (!r) continue;
    if (r.status === 'pass') p++;
    else if (r.status === 'fail') f++;
    else if (r.status === 'skip') s++;
  }}
  document.getElementById('stats').textContent = `Done ${{p+f+s}}/${{total}} · PASS ${{p}} · FAIL ${{f}} · SKIP ${{s}}`;
}}

function renderSvg() {{
  const svg = document.getElementById('pcbSvg');
  svg.setAttribute('viewBox', `${{view.x}} ${{view.y}} ${{view.w}} ${{view.h}}`);
  const bw = STATE.board.width_mm, bh = STATE.board.height_mm;
  const sel = STATE.steps.find(s => s.id === selectedId) || null;
  const targetRefs = new Set();
  if (sel) {{
    if (sel.probe_pos && sel.probe_pos.ref) targetRefs.add(sel.probe_pos.ref);
    if (sel.probe_neg && sel.probe_neg.ref) targetRefs.add(sel.probe_neg.ref);
  }}
  const out = [];
  if (STATE.board.outline_polygon_mm && STATE.board.outline_polygon_mm.length >= 3) {{
    const pts = STATE.board.outline_polygon_mm.map(p => `${{mapX(p[0])}},${{p[1]}}`).join(' ');
    out.push(`<polygon points="${{pts}}" fill="#0f2b1d" stroke="#22c55e" stroke-width="0.35"/>`);
  }} else {{
    out.push(`<rect x="0" y="0" width="${{bw}}" height="${{bh}}" rx="0.8" fill="#0f2b1d" stroke="#22c55e" stroke-width="0.35"/>`);
  }}
  for (const h of (STATE.board.mounting_holes || [])) {{
    const r = ((h.drill_mm || h.diameter_mm || 3.2) / 2);
    out.push(`<circle cx="${{mapX(h.x_mm)}}" cy="${{h.y_mm}}" r="${{r}}" fill="#090d16" stroke="#94a3b8" stroke-width="0.2"/>`);
  }}
  for (const c of STATE.components) {{
    if (c.side !== activeSide) continue;
    const isHit = targetRefs.has(c.ref);
    const dim = targetRefs.size > 0 && !isHit;
    const [x0, y0, x1, y1] = c.bbox;
    const rx0 = Math.min(mapX(x0), mapX(x1));
    const rw = Math.abs(x1 - x0);
    const rh = Math.abs(y1 - y0);
    const op = dim ? 0.28 : 0.95;
    out.push(`<g opacity="${{op}}">`);
    out.push(`<rect x="${{rx0}}" y="${{y0}}" width="${{rw}}" height="${{rh}}" fill="${{isHit ? '#1e3a5f' : '#1e293b'}}" stroke="${{isHit ? '#38bdf8' : '#64748b'}}" stroke-width="${{isHit ? 0.28 : 0.12}}"/>`);
    for (const p of (c.pads || [])) {{
      out.push(`<rect x="${{mapX(p.x) - p.w/2}}" y="${{p.y - p.h/2}}" width="${{p.w}}" height="${{p.h}}" fill="#d4af37" opacity="0.85"/>`);
    }}
    out.push(`<text x="${{rx0 + rw/2}}" y="${{y0 + rh/2}}" font-size="${{Math.max(1.1, Math.min(2.4, Math.min(rw, rh)*0.45))}}" fill="#e2e8f0" text-anchor="middle" dominant-baseline="central">${{esc(c.ref)}}</text>`);
    out.push(`</g>`);
  }}
  const drawProbe = (probe, color, sym) => {{
    if (!probe || probe.x_mm == null || probe.y_mm == null) return;
    if (probe.side && probe.side !== activeSide) return;
    const px = mapX(probe.x_mm), py = probe.y_mm;
    out.push(`<circle class="pulse" cx="${{px}}" cy="${{py}}" r="2.2" fill="none" stroke="${{color}}" stroke-width="0.45"/>`);
    out.push(`<circle cx="${{px}}" cy="${{py}}" r="1.4" fill="${{color}}" stroke="#ffffff" stroke-width="0.25"/>`);
    out.push(`<text x="${{px}}" y="${{py - 2.2}}" font-size="2.1" font-weight="700" fill="${{color}}" stroke="#090d16" stroke-width="0.35" paint-order="stroke" text-anchor="middle">${{sym}} ${{esc(probe.label)}}</text>`);
  }};
  let cross = false;
  if (sel) {{
    drawProbe(sel.probe_pos, '#ef4444', '+');
    drawProbe(sel.probe_neg, '#22d3ee', '−');
    if (sel.probe_pos && sel.probe_neg && sel.probe_pos.side && sel.probe_neg.side && sel.probe_pos.side !== sel.probe_neg.side) {{
      cross = true;
    }}
  }}
  document.getElementById('crossBadge').style.display = cross ? 'inline-block' : 'none';
  document.getElementById('sideBadge').textContent = `Side: ${{activeSide === 'top' ? 'Top (F.Cu)' : 'Bottom (B.Cu)'}}`;
  document.getElementById('btnTop').classList.toggle('active', activeSide === 'top');
  document.getElementById('btnBot').classList.toggle('active', activeSide === 'bottom');
  svg.innerHTML = out.join('');
}}

function powerOffSafe() {{
  const checks = STATE.steps.filter(s => ['continuity', 'isolation', 'diff_pair'].includes(s.phase));
  if (!checks.length) return {{ ok: true, msg: '' }};
  const failed = checks.filter(s => (STATE.results[s.id] || {{}}).status === 'fail');
  if (failed.length) return {{ ok: false, msg: `STOP: ${{failed.length}} power-off check(s) FAILED — do not apply power!` }};
  const pending = checks.filter(s => !(STATE.results[s.id] || {{}}).status);
  if (pending.length) return {{ ok: false, msg: `Warning: ${{pending.length}} Power-Off continuity/isolation/diff-pair check(s) not completed yet.` }};
  return {{ ok: true, msg: '' }};
}}

function saveResults() {{
  fetch('/api/results', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', '{TOKEN_HEADER}': SESSION_TOKEN }},
    body: JSON.stringify(STATE.results),
  }}).catch(() => {{}});
}}

function setStatus(id, status) {{
  STATE.results[id] = STATE.results[id] || {{}};
  STATE.results[id].status = STATE.results[id].status === status ? '' : status;
  saveResults();
  renderSteps();
  updateStats();
}}

function selectStep(id) {{
  selectedId = id;
  const st = STATE.steps.find(s => s.id === id);
  if (st && st.probe_pos && st.probe_pos.side) activeSide = st.probe_pos.side;
  else if (st && st.probe_neg && st.probe_neg.side) activeSide = st.probe_neg.side;
  renderSvg();
  renderSteps();
}}

function renderSteps() {{
  const container = document.getElementById('stepList');
  const labels = {{
    visual: '1. Visual Inspection (Power Off)',
    continuity: '2a. Continuity & Resistance (Power Off)',
    isolation: '2b. Rail-to-Rail Isolation (Power Off)',
    diff_pair: '2c. Differential Pairs (Power Off)',
    power_on: '3. Current-Limited Power-On (50–100 mA)',
    functional: '4. Functional Checks',
  }};
  const order = ['visual','continuity','isolation','diff_pair','power_on','functional'];
  const safety = powerOffSafe();
  const parts = [];
  for (const ph of order) {{
    const grp = STATE.steps.filter(s => s.phase === ph);
    if (!grp.length) continue;
    parts.push(`<div class="phase-hdr">${{labels[ph] || ph}}</div>`);
    if (ph === 'power_on' && !safety.ok) {{
      parts.push(`<div class="safety-banner">${{esc(safety.msg)}}</div>`);
    }}
    for (const st of grp) {{
      const r = STATE.results[st.id] || {{}};
      const cls = ['step', st.id === selectedId ? 'selected' : '', r.status || ''].join(' ');
      const probes = [];
      if (st.probe_pos) probes.push(`<span class="probe-pos">+ ${{esc(st.probe_pos.label)}}</span>`);
      if (st.probe_neg) probes.push(`<span class="probe-neg">− ${{esc(st.probe_neg.label)}}</span>`);
      const unitPh = st.unit ? ` (${{esc(st.unit)}})` : '';
      parts.push(`<div class="${{cls}}" data-id="${{esc(st.id)}}">
        <div class="step-title">${{esc(st.title)}}</div>
        <div class="step-meta">${{probes.join(' · ')}}<span>Expected: ${{esc(st.expected)}}</span></div>
        <div class="controls">
          <button type="button" class="status-btn ${{r.status==='pass'?'p-on':''}}" data-id="${{esc(st.id)}}" data-status="pass">PASS</button>
          <button type="button" class="status-btn ${{r.status==='fail'?'f-on':''}}" data-id="${{esc(st.id)}}" data-status="fail">FAIL</button>
          <button type="button" class="status-btn ${{r.status==='skip'?'s-on':''}}" data-id="${{esc(st.id)}}" data-status="skip">SKIP</button>
          <input type="text" class="result-input" data-id="${{esc(st.id)}}" data-field="measured" placeholder="Value${{unitPh}}" value="${{esc(r.measured || '')}}" />
          <input type="text" class="result-input note" data-id="${{esc(st.id)}}" data-field="note" placeholder="Note" value="${{esc(r.note || '')}}" />
        </div>
      </div>`);
    }}
  }}
  container.innerHTML = parts.join('');
  container.querySelectorAll('.step').forEach(el => {{
    el.addEventListener('click', () => selectStep(el.dataset.id));
  }});
  container.querySelectorAll('.controls').forEach(el => {{
    el.addEventListener('click', e => e.stopPropagation());
  }});
  container.querySelectorAll('.status-btn').forEach(btn => {{
    btn.addEventListener('click', () => setStatus(btn.dataset.id, btn.dataset.status));
  }});
  container.querySelectorAll('.result-input').forEach(inp => {{
    inp.addEventListener('change', () => {{
      const id = inp.dataset.id;
      const field = inp.dataset.field;
      STATE.results[id] = Object.assign(STATE.results[id] || {{}}, {{ [field]: inp.value }});
      saveResults();
    }});
  }});
}}

document.getElementById('btnTop').onclick = () => {{ activeSide = 'top'; renderSvg(); }};
document.getElementById('btnBot').onclick = () => {{ activeSide = 'bottom'; renderSvg(); }};
document.getElementById('btnReset').onclick = () => {{
  view = {{ x: -4, y: -4, w: STATE.board.width_mm + 8, h: STATE.board.height_mm + 8 }};
  renderSvg();
}};

const svg = document.getElementById('pcbSvg');
svg.addEventListener('wheel', e => {{
  e.preventDefault();
  const rect = svg.getBoundingClientRect();
  const mx = view.x + ((e.clientX - rect.left) / rect.width) * view.w;
  const my = view.y + ((e.clientY - rect.top) / rect.height) * view.h;
  const scale = e.deltaY > 0 ? 1.15 : 0.87;
  view.w *= scale; view.h *= scale;
  view.x = mx - ((e.clientX - rect.left) / rect.width) * view.w;
  view.y = my - ((e.clientY - rect.top) / rect.height) * view.h;
  renderSvg();
}}, {{ passive: false }});
svg.addEventListener('mousedown', e => {{ drag = {{ x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }}; }});
window.addEventListener('mousemove', e => {{
  if (!drag) return;
  const rect = svg.getBoundingClientRect();
  view.x = drag.vx - ((e.clientX - drag.x) / rect.width) * view.w;
  view.y = drag.vy - ((e.clientY - drag.y) / rect.height) * view.h;
  renderSvg();
}});
window.addEventListener('mouseup', () => {{ drag = null; }});
window.addEventListener('beforeunload', () => {{
  navigator.sendBeacon('/api/shutdown?token=' + encodeURIComponent(SESSION_TOKEN));
}});

updateStats();
renderSteps();
renderSvg();
</script>
</body>
</html>
"""


def serve_bringup_ui(
    workspace_dir: Path,
    host: str = "127.0.0.1",
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Start local HTTP server serving the interactive SVG bring-up workbench."""
    ws = Path(workspace_dir).resolve()
    state = load_bringup_state(ws)
    session_token = new_session_token()
    html_bytes = render_bringup_html(state, session_token=session_token).encode("utf-8")

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/results":
                ok, status, err_msg, raw = validate_local_post(
                    self,
                    bound_host=host,
                    bound_port=server.server_port,
                    session_token=session_token,
                    require_json=True,
                )
                if not ok:
                    self.send_error(status, err_msg)
                    return
                try:
                    data = json.loads((raw or b"{}").decode("utf-8"))
                    if not isinstance(data, dict):
                        raise TypeError("Expected JSON object")
                    save_bringup_results(ws, data)
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    self.send_error(HTTPStatus.BAD_REQUEST, str(exc))
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                return
            if path == "/api/shutdown":
                ok, status, err_msg, _ = validate_local_post(
                    self,
                    bound_host=host,
                    bound_port=server.server_port,
                    session_token=session_token,
                    require_json=False,
                )
                if not ok:
                    self.send_error(status, err_msg)
                    return
                self.send_response(HTTPStatus.OK)
                self.end_headers()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.send_error(HTTPStatus.NOT_FOUND)

    server = LocalUiServer((host, port), _Handler)
    server.session_token = session_token
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"Bring-Up UI running at {url} (close browser tab or Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
