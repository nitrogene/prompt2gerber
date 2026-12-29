"""Interactive 3D Enclosure + PCB Fit Viewer (`prompt2gerber enclosure ui .`).

Serves a local Three.js web UI loading `pcb_preview.glb`, `enclosure_bottom.stl`,
and `enclosure_top.stl` with a Compact / Exploded view toggle and shell opacity.
"""

from __future__ import annotations

import html
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from prompt2gerber.engines.enclosure import build_enclosure
from prompt2gerber.kicad.pcb_adapter import export_pcb_glb, extract_board_geometry
from prompt2gerber.schemas import BoardConstraints, Netlist
from prompt2gerber.ui_security import (
    TOKEN_HEADER,
    new_session_token,
    safe_json_for_script,
    validate_local_post,
)

_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>prompt2gerber — 3D Enclosure Fit Viewer</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; overflow: hidden; }
  #hud { position: fixed; top: 12px; left: 12px; z-index: 10; background: rgba(15, 23, 42, 0.88);
         border: 1px solid #334155; border-radius: 10px; padding: 12px 14px; width: 280px; backdrop-filter: blur(8px); }
  h1 { margin: 0 0 8px 0; font-size: 14px; font-weight: 600; color: #38bdf8; }
  .row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 8px 0; font-size: 12px; }
  .btns { display: flex; gap: 6px; flex-wrap: wrap; margin: 8px 0; }
  button { background: #1e293b; color: #e2e8f0; border: 1px solid #475569; border-radius: 6px;
           padding: 5px 9px; font-size: 12px; cursor: pointer; }
  button.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  input[type="range"] { flex: 1; }
  .meta { font-size: 11px; color: #94a3b8; margin-top: 8px; line-height: 1.4; }
  #canvas-wrap { width: 100vw; height: 100vh; }
</style>
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/"
  }
}
</script>
</head>
<body>
<div id="hud">
  <h1>__PROJECT__ — 3D Enclosure Fit</h1>
  <div class="btns">
    <button id="btn-compact" class="active">Compact</button>
    <button id="btn-exploded">Exploded</button>
  </div>
  <div class="row">
    <span>Explode (mm)</span>
    <input id="explode-range" type="range" min="0" max="35" step="0.5" value="0" />
    <span id="explode-val">0</span>
  </div>
  <div class="row">
    <span>Shell Opacity</span>
    <input id="opacity-range" type="range" min="0.1" max="1" step="0.05" value="0.55" />
    <span id="opacity-val">0.55</span>
  </div>
  <div class="btns">
    <button id="tog-top" class="active">Top Shell</button>
    <button id="tog-bot" class="active">Bottom Shell</button>
    <button id="tog-pcb" class="active">PCB</button>
  </div>
  <div class="btns">
    <button data-cam="iso">Iso</button>
    <button data-cam="top">Top</button>
    <button data-cam="front">Front</button>
    <button data-cam="side">Side</button>
  </div>
  <div class="meta" id="meta">Loading 3D meshes...</div>
</div>
<div id="canvas-wrap"></div>
<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const META = __META_JSON__;
const wrap = document.getElementById('canvas-wrap');
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0f172a);

const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.1, 2000);
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.setPixelRatio(window.devicePixelRatio);
wrap.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;

scene.add(new THREE.AmbientLight(0xffffff, 0.9));
const dir1 = new THREE.DirectionalLight(0xffffff, 1.1);
dir1.position.set(120, 180, 120);
scene.add(dir1);
const dir2 = new THREE.DirectionalLight(0x93c5fd, 0.5);
dir2.position.set(-120, -100, -120);
scene.add(dir2);

const cx = META.board_width_mm / 2;
const cz = META.board_height_mm / 2;
controls.target.set(cx, 2, cz);

function setCam(mode) {
  const span = Math.max(META.board_width_mm, META.board_height_mm, 40);
  if (mode === 'top') camera.position.set(cx, span * 1.45, cz + 0.01);
  else if (mode === 'front') camera.position.set(cx, 12, cz + span * 1.35);
  else if (mode === 'side') camera.position.set(cx + span * 1.35, 12, cz);
  else camera.position.set(cx + span * 0.9, span * 0.85, cz + span * 1.0);
  controls.update();
}
setCam('iso');

const topMat = new THREE.MeshStandardMaterial({ color: 0x38bdf8, roughness: 0.45, transparent: true, opacity: 0.55 });
const botMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.55, transparent: true, opacity: 0.55 });
let topMesh = null, botMesh = null, pcbGroup = null;

const stlLoader = new STLLoader();
stlLoader.load('/assets/enclosure_top.stl', (geom) => {
  topMesh = new THREE.Mesh(geom, topMat);
  topMesh.rotation.x = -Math.PI / 2;
  scene.add(topMesh);
});
stlLoader.load('/assets/enclosure_bottom.stl', (geom) => {
  botMesh = new THREE.Mesh(geom, botMat);
  botMesh.rotation.x = -Math.PI / 2;
  scene.add(botMesh);
});

if (META.has_glb) {
  const gltfLoader = new GLTFLoader();
  gltfLoader.load('/assets/pcb_preview.glb', (gltf) => {
    pcbGroup = gltf.scene;
    const box = new THREE.Box3().setFromObject(pcbGroup);
    const size = new THREE.Vector3();
    box.getSize(size);
    // KiCad exports glTF in meters (0.001 = 1 mm); scale to mm if < 2.0
    if (size.x > 0 && size.x < 2.0) {
      pcbGroup.scale.set(1000, 1000, 1000);
    }
    const scaledBox = new THREE.Box3().setFromObject(pcbGroup);
    const center = new THREE.Vector3();
    scaledBox.getCenter(center);
    pcbGroup.position.x += cx - center.x;
    pcbGroup.position.z += cz - center.z;
    pcbGroup.position.y -= scaledBox.min.y;
    scene.add(pcbGroup);
  });
}

function applyExplode(mm) {
  if (topMesh) topMesh.position.y = mm;
  if (botMesh) botMesh.position.y = -mm;
}

const expRange = document.getElementById('explode-range');
const expVal = document.getElementById('explode-val');
const btnCompact = document.getElementById('btn-compact');
const btnExploded = document.getElementById('btn-exploded');
function setExplode(mm) {
  expRange.value = String(mm);
  expVal.textContent = String(mm);
  applyExplode(mm);
  btnCompact.classList.toggle('active', mm === 0);
  btnExploded.classList.toggle('active', mm > 0);
}
btnCompact.onclick = () => setExplode(0);
btnExploded.onclick = () => setExplode(18);
expRange.oninput = (e) => setExplode(parseFloat(e.target.value));

const opRange = document.getElementById('opacity-range');
const opVal = document.getElementById('opacity-val');
opRange.oninput = (e) => {
  const v = parseFloat(e.target.value);
  opVal.textContent = v.toFixed(2);
  topMat.opacity = v;
  botMat.opacity = v;
};

document.getElementById('tog-top').onclick = (e) => {
  e.target.classList.toggle('active');
  if (topMesh) topMesh.visible = e.target.classList.contains('active');
};
document.getElementById('tog-bot').onclick = (e) => {
  e.target.classList.toggle('active');
  if (botMesh) botMesh.visible = e.target.classList.contains('active');
};
document.getElementById('tog-pcb').onclick = (e) => {
  e.target.classList.toggle('active');
  if (pcbGroup) pcbGroup.visible = e.target.classList.contains('active');
};
document.querySelectorAll('[data-cam]').forEach((b) => {
  b.onclick = () => setCam(b.dataset.cam);
});

document.getElementById('meta').textContent =
  `Board: ${META.board_width_mm} x ${META.board_height_mm} mm | Cutouts: ${META.cutouts.length} | GLB: ${META.has_glb ? 'yes' : 'no'}`;

window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});
function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}
animate();

// Keep server alive while tab is open; notify on close so CLI exits cleanly.
const SESSION_TOKEN = __TOKEN_JSON__;
setInterval(() => {
  fetch('/api/ping', {
    method: 'POST',
    headers: { '__TOKEN_HEADER__': SESSION_TOKEN },
    keepalive: true,
  }).catch(() => {});
}, 2000);
window.addEventListener('pagehide', () => {
  if (navigator.sendBeacon) {
    navigator.sendBeacon('/api/close?token=' + encodeURIComponent(SESSION_TOKEN));
  }
});
</script>
</body>
</html>
"""


def build_enclosure_viewer_payload(workspace_dir: Path) -> tuple[dict[str, Any], Path]:
    """Ensure STL + GLB assets exist in `fab/enclosure/` and return `(meta, enc_dir)`."""
    ws = Path(workspace_dir).resolve()
    constraints = BoardConstraints.model_validate_json(
        (ws / "constraints.json").read_text(encoding="utf-8")
    )
    netlist = Netlist.model_validate_json((ws / "netlist.json").read_text(encoding="utf-8"))
    project_name = netlist.project or ws.name
    pcb_file = ws / f"{project_name}.kicad_pcb"

    snapshot = extract_board_geometry(pcb_file) if pcb_file.is_file() else None
    enc_res = build_enclosure(ws, constraints, snapshot)

    glb_file = enc_res.enclosure_dir / "pcb_preview.glb"
    has_glb = False
    if pcb_file.is_file():
        if glb_file.is_file():
            has_glb = True
        else:
            has_glb = export_pcb_glb(pcb_file, glb_file) is not None

    meta = {
        "project": project_name,
        "board_width_mm": enc_res.board_width_mm,
        "board_height_mm": enc_res.board_height_mm,
        "inner_height_mm": enc_res.inner_height_mm,
        "cutouts": [
            {"ref": c.ref, "edge": c.edge, "width_mm": c.width_mm, "height_mm": c.height_mm}
            for c in enc_res.cutouts
        ],
        "has_glb": has_glb,
    }
    return meta, enc_res.enclosure_dir


def render_enclosure_ui_html(meta: dict[str, Any], *, session_token: str = "") -> str:
    """Render the self-contained Three.js HTML page for `enclosure ui`."""
    return (
        _HTML_TEMPLATE.replace("__PROJECT__", html.escape(str(meta.get("project", "PCB"))))
        .replace("__META_JSON__", safe_json_for_script(meta))
        .replace("__TOKEN_JSON__", safe_json_for_script(session_token))
        .replace("__TOKEN_HEADER__", TOKEN_HEADER)
    )


def serve_enclosure_ui(
    workspace_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Start a local HTTP server hosting the interactive 3D enclosure fit viewer."""
    meta, enc_dir = build_enclosure_viewer_payload(workspace_dir)
    session_token = new_session_token()
    html_bytes = render_enclosure_ui_html(meta, session_token=session_token).encode("utf-8")
    state = {"last_seen": time.monotonic(), "connected": False, "closed": False}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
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
            path = urlparse(self.path).path
            if path == "/api/ping":
                state["last_seen"] = time.monotonic()
                state["connected"] = True
                state["closed"] = False
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            if path == "/api/close":
                state["closed"] = True
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()

                def _delayed_shutdown() -> None:
                    time.sleep(0.8)
                    if state["closed"]:
                        server.shutdown()

                threading.Thread(target=_delayed_shutdown, daemon=True).start()
                return
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                state["last_seen"] = time.monotonic()
                state["connected"] = True
                state["closed"] = False
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            asset_map = {
                "/assets/enclosure_top.stl": ("model/stl", enc_dir / "enclosure_top.stl"),
                "/assets/enclosure_bottom.stl": ("model/stl", enc_dir / "enclosure_bottom.stl"),
                "/assets/pcb_preview.glb": ("model/gltf-binary", enc_dir / "pcb_preview.glb"),
            }
            if path in asset_map:
                ctype, fpath = asset_map[path]
                if fpath.is_file():
                    data = fpath.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

    server = ThreadingHTTPServer((host, port), _Handler)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"Enclosure 3D Fit Viewer running at {url} (closes automatically when tab is closed)")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    stop_watchdog = threading.Event()

    def _watchdog() -> None:
        while not stop_watchdog.wait(2.0):
            if state["connected"] and (time.monotonic() - state["last_seen"] > 10.0):
                server.shutdown()
                return

    threading.Thread(target=_watchdog, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_watchdog.set()
        server.server_close()
