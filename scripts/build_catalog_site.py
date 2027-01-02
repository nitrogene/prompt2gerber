#!/usr/bin/env python3
"""Build the static GitHub Pages component catalog search site (`_site/`)."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENTS_DIR = REPO_ROOT / "data" / "components"
GITHUB_REPO = "nitrogene/prompt2gerber"
GITHUB_BRANCH = "master"

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>prompt2gerber — Component Catalog</title>
  <style>
    :root {
      --bg: #0f172a;
      --surface: #1e293b;
      --surface-2: #0b1220;
      --border: #334155;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --green: #22c55e;
      --cyan: #06b6d4;
      --amber: #f59e0b;
      --slate: #64748b;
      --radius: 10px;
      --font: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: var(--font);
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    header {
      border-bottom: 1px solid var(--border);
      background: linear-gradient(180deg, #162033 0%, var(--bg) 100%);
      padding: 20px 24px 16px;
    }
    .wrap { max-width: 1280px; margin: 0 auto; }
    .top-row {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
    }
    h1 { margin: 0; font-size: 1.45rem; letter-spacing: -0.02em; }
    h1 span { color: var(--accent); }
    .stats {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
      font-size: 0.82rem;
    }
    .stat-pill {
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--muted);
    }
    .stat-pill b { color: var(--text); margin-right: 4px; }
    .controls {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      padding: 16px 24px 8px;
      max-width: 1280px;
      margin: 0 auto;
    }
    input[type="search"], select {
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: var(--radius);
      padding: 10px 14px;
      font-size: 0.92rem;
      outline: none;
    }
    input[type="search"] { flex: 1 1 320px; }
    input[type="search"]:focus, select:focus { border-color: var(--accent); }
    .count-line {
      max-width: 1280px;
      margin: 0 auto;
      padding: 4px 24px 10px;
      color: var(--muted);
      font-size: 0.85rem;
    }
    main {
      max-width: 1280px;
      margin: 0 auto;
      padding: 0 24px 48px;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      font-size: 0.88rem;
    }
    th, td {
      text-align: left;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }
    th {
      background: var(--surface-2);
      color: var(--muted);
      font-weight: 600;
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    tbody tr { cursor: pointer; transition: background 0.12s; }
    tbody tr:hover { background: rgba(56, 189, 248, 0.08); }
    tbody tr:last-child td { border-bottom: none; }
    .mono { font-family: var(--mono); font-size: 0.82rem; }
    .muted { color: var(--muted); }
    .badge {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      white-space: nowrap;
      border: 1px solid transparent;
    }
    .b-hardware_verified, .b-human_verified {
      color: #86efac; background: rgba(34,197,94,0.14); border-color: rgba(34,197,94,0.35);
    }
    .b-cross_verified {
      color: #67e8f9; background: rgba(6,182,212,0.14); border-color: rgba(6,182,212,0.35);
    }
    .b-ai_extracted {
      color: #fcd34d; background: rgba(245,158,11,0.14); border-color: rgba(245,158,11,0.35);
    }
    .b-todo {
      color: #cbd5e1; background: rgba(100,116,139,0.2); border-color: rgba(100,116,139,0.35);
    }
    .drawer-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(2, 6, 23, 0.72);
      display: none;
      justify-content: flex-end;
      z-index: 50;
    }
    .drawer-backdrop.open { display: flex; }
    .drawer {
      width: min(760px, 96vw);
      height: 100vh;
      overflow-y: auto;
      background: var(--bg);
      border-left: 1px solid var(--border);
      padding: 24px;
    }
    .drawer-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 14px;
      margin-bottom: 16px;
    }
    .drawer h2 { margin: 0 0 4px; font-size: 1.35rem; }
    .drawer h3 {
      margin: 20px 0 8px;
      font-size: 0.92rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--accent);
    }
    .btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 6px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.82rem;
      cursor: pointer;
    }
    .btn:hover { border-color: var(--accent); text-decoration: none; }
    .btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
    .kv {
      display: grid;
      grid-template-columns: 150px 1fr;
      gap: 6px 12px;
      font-size: 0.86rem;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px;
    }
    .kv dt { color: var(--muted); }
    .kv dd { margin: 0; word-break: break-word; }
    ul.clean { margin: 6px 0; padding-left: 20px; font-size: 0.86rem; }
    .code-box {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 12px;
      font-family: var(--mono);
      font-size: 0.8rem;
      overflow-x: auto;
    }
    @media (max-width: 780px) {
      .hide-sm { display: none; }
      .kv { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header>
    <div class="wrap">
      <div class="top-row">
        <h1><span>prompt2gerber</span> Component Catalog</h1>
        <div class="muted" style="font-size:0.84rem;">
          <a href="https://github.com/nitrogene/prompt2gerber" target="_blank" rel="noopener">GitHub Repo</a>
          &middot;
          <a href="components-index.json" target="_blank" rel="noopener">Raw Index JSON</a>
        </div>
      </div>
      <div class="stats" id="stats">Loading catalog...</div>
    </div>
  </header>

  <div class="controls">
    <input type="search" id="q" placeholder="Search MPN, manufacturer, role, package, footprint, or pin name..." autocomplete="off">
    <select id="family"><option value="">All families</option></select>
    <select id="tier">
      <option value="">All tiers</option>
      <option value="hardware_verified">Hardware Verified</option>
      <option value="human_verified">Human Verified</option>
      <option value="cross_verified">Cross-Verified</option>
      <option value="ai_extracted">AI Extracted</option>
      <option value="todo">To Do</option>
    </select>
  </div>
  <div class="count-line" id="countLine"></div>

  <main>
    <table>
      <thead>
        <tr>
          <th>MPN</th>
          <th>Manufacturer</th>
          <th>Family</th>
          <th>Tier</th>
          <th class="hide-sm">Package</th>
          <th class="hide-sm">Footprint / Role</th>
          <th class="hide-sm">Pins</th>
        </tr>
      </thead>
      <tbody id="rows"></tbody>
    </table>
  </main>

  <div class="drawer-backdrop" id="backdrop">
    <aside class="drawer" id="drawer" role="dialog" aria-modal="true"></aside>
  </div>

  <script>
    const TIER_LABELS = {
      hardware_verified: "Hardware Verified",
      human_verified: "Human Verified",
      cross_verified: "Cross-Verified",
      ai_extracted: "AI Extracted",
      todo: "To Do",
    };

    const state = { entries: [], filtered: [] };
    const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));

    function badge(tier) {
      const cls = TIER_LABELS[tier] ? `b-${tier}` : "b-todo";
      return `<span class="badge ${cls}">${esc(TIER_LABELS[tier] || tier)}</span>`;
    }

    function renderStats(meta) {
      const t = meta.tiers || {};
      document.getElementById("stats").innerHTML = [
        `<span class="stat-pill"><b>${meta.total}</b>tracked</span>`,
        `<span class="stat-pill"><b>${(t.human_verified || 0) + (t.hardware_verified || 0)}</b>human/hw verified</span>`,
        `<span class="stat-pill"><b>${t.cross_verified || 0}</b>cross-verified</span>`,
        `<span class="stat-pill"><b>${t.ai_extracted || 0}</b>AI extracted</span>`,
        `<span class="stat-pill"><b>${t.todo || 0}</b>to do</span>`,
      ].join("");
    }

    function applyFilters() {
      const q = document.getElementById("q").value.trim().toLowerCase();
      const fam = document.getElementById("family").value;
      const tier = document.getElementById("tier").value;
      const tokens = q ? q.split(/\s+/) : [];

      state.filtered = state.entries.filter((e) => {
        if (fam && e.family !== fam) return false;
        if (tier && e.tier !== tier) return false;
        if (!tokens.length) return true;
        return tokens.every((tok) => e._search.includes(tok));
      });

      document.getElementById("countLine").textContent =
        `Showing ${state.filtered.length} of ${state.entries.length} entries`;

      const tbody = document.getElementById("rows");
      tbody.innerHTML = state.filtered.slice(0, 600).map((e, i) => `
        <tr data-idx="${i}">
          <td class="mono"><b>${esc(e.mpn)}</b></td>
          <td>${esc(e.manufacturer)}</td>
          <td class="muted">${esc(e.family)}</td>
          <td>${badge(e.tier)}</td>
          <td class="hide-sm mono muted">${esc(e.package || "—")}</td>
          <td class="hide-sm">${esc(e.role || e.footprint || "—")}${e.footprint && e.role ? `<div class="mono muted">${esc(e.footprint)}</div>` : ""}</td>
          <td class="hide-sm muted">${e.pin_count || "—"}</td>
        </tr>
      `).join("");

      tbody.querySelectorAll("tr").forEach((tr) => {
        tr.addEventListener("click", () => openDrawer(state.filtered[Number(tr.dataset.idx)]));
      });
    }

    function openDrawer(e) {
      const cliCmd = `prompt2gerber components verify --mpn "${e.mpn}"`;
      const issueUrl = `https://github.com/nitrogene/prompt2gerber/issues/new?title=${encodeURIComponent(`[Catalog] ${e.mpn}: review / update`)}&body=${encodeURIComponent(`Component: \`${e.mpn}\` (${e.family})\nFile: \`${e.file || "N/A"}\`\nCurrent tier: \`${e.tier}\`\n\nDetails:\n`)}`;
      const pinsHtml = (e.pins || []).length ? `
        <h3>Pinout (${e.pins.length})</h3>
        <table>
          <thead><tr><th>#</th><th>Name</th><th>Type</th><th>Description</th><th>Cite</th></tr></thead>
          <tbody>
            ${e.pins.map((p) => `
              <tr>
                <td class="mono">${esc(p.number)}</td>
                <td class="mono"><b>${esc(p.name)}</b></td>
                <td class="muted">${esc(p.type)}</td>
                <td>${esc(p.description || "")}</td>
                <td class="mono muted">${p.cite ? `p.${esc(p.cite.page)}` : ""}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>` : "";

      const ratingEntries = Object.entries(e.ratings || {});
      const ratingsHtml = ratingEntries.length ? `
        <h3>Ratings</h3>
        <dl class="kv">${ratingEntries.map(([k, v]) => `<dt class="mono">${esc(k)}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}</dl>` : "";

      const rcHtml = (e.reference_circuits || []).length ? `
        <h3>Reference Circuits (${e.reference_circuits.length})</h3>
        ${e.reference_circuits.map((rc) => `
          <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:12px;margin-bottom:8px;">
            <b>${esc(rc.title || rc.id)}</b> <span class="muted mono">(p.${esc(rc.source?.page || "?")})</span>
            <ul class="clean">${(rc.parts || []).map((pt) => `<li><span class="mono">${esc(pt.ref)}</span>: ${esc(pt.value)} (${esc(pt.kind)})</li>`).join("")}</ul>
          </div>
        `).join("")}` : "";

      const guideHtml = (title, items) => (items || []).length ? `
        <h3>${esc(title)}</h3>
        <ul class="clean">${items.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : "";

      document.getElementById("drawer").innerHTML = `
        <div class="drawer-head">
          <div>
            <h2>${esc(e.mpn)} ${badge(e.tier)}</h2>
            <div class="muted">${esc(e.manufacturer)} &middot; ${esc(e.family)}</div>
          </div>
          <button class="btn" id="closeDrawer">Close</button>
        </div>
        <div class="code-box">
          <span>${esc(cliCmd)}</span>
          <button class="btn" id="copyCli">Copy</button>
        </div>
        <div class="btn-row">
          ${e.datasheet_url ? `<a class="btn" href="${esc(e.datasheet_url)}" target="_blank" rel="noopener">Datasheet PDF</a>` : ""}
          ${e.github_url ? `<a class="btn" href="${esc(e.github_url)}" target="_blank" rel="noopener">View JSON on GitHub</a>` : ""}
          <a class="btn" href="${issueUrl}" target="_blank" rel="noopener">Report / Submit Review</a>
        </div>
        <dl class="kv">
          <dt>Role</dt><dd>${esc(e.role || "—")}</dd>
          <dt>Package</dt><dd class="mono">${esc(e.package || "—")}</dd>
          <dt>KiCad Symbol</dt><dd class="mono">${esc(e.symbol || "—")}</dd>
          <dt>KiCad Footprint</dt><dd class="mono">${esc(e.footprint || "—")}</dd>
          <dt>Datasheet Rev</dt><dd class="mono">${esc(e.datasheet_revision || "—")}</dd>
          <dt>SHA-256</dt><dd class="mono muted">${esc(e.datasheet_sha256 || "—")}</dd>
        </dl>
        ${ratingsHtml}
        ${pinsHtml}
        ${rcHtml}
        ${guideHtml("Schematic Guidelines", e.schematic_guidelines)}
        ${guideHtml("PCB Guidelines", e.pcb_guidelines)}
      `;

      document.getElementById("closeDrawer").addEventListener("click", closeDrawer);
      document.getElementById("copyCli").addEventListener("click", (ev) => {
        navigator.clipboard?.writeText(cliCmd);
        ev.target.textContent = "Copied!";
        setTimeout(() => { ev.target.textContent = "Copy"; }, 1200);
      });
      document.getElementById("backdrop").classList.add("open");
    }

    function closeDrawer() {
      document.getElementById("backdrop").classList.remove("open");
    }

    document.getElementById("backdrop").addEventListener("click", (ev) => {
      if (ev.target.id === "backdrop") closeDrawer();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") closeDrawer();
    });
    document.getElementById("q").addEventListener("input", applyFilters);
    document.getElementById("family").addEventListener("change", applyFilters);
    document.getElementById("tier").addEventListener("change", applyFilters);

    fetch("components-index.json")
      .then((r) => r.json())
      .then((data) => {
        renderStats(data.meta);
        const fams = [...new Set(data.entries.map((e) => e.family).filter(Boolean))].sort();
        const famSel = document.getElementById("family");
        fams.forEach((f) => {
          const opt = document.createElement("option");
          opt.value = f;
          opt.textContent = f;
          famSel.appendChild(opt);
        });
        state.entries = data.entries.map((e) => ({
          ...e,
          _search: [
            e.mpn, e.manufacturer, e.family, e.role, e.package, e.symbol, e.footprint,
            ...(e.pins || []).map((p) => `${p.number} ${p.name}`),
          ].join(" ").toLowerCase(),
        }));
        applyFilters();
      })
      .catch((err) => {
        document.getElementById("stats").textContent = `Failed to load catalog: ${err}`;
      });
  </script>
</body>
</html>
"""


def build_index(components_dir: Path = COMPONENTS_DIR) -> dict[str, Any]:
    """Assemble the static search index from `catalog.json` + component JSON files."""
    catalog_path = components_dir / "catalog.json"
    raw_catalog = json.loads(catalog_path.read_text(encoding="utf-8-sig")) if catalog_path.is_file() else {}
    catalog_entries = raw_catalog.get("entries", [])

    # Load full component definitions keyed by MPN
    full_by_mpn: dict[str, tuple[str, dict[str, Any]]] = {}
    for json_file in sorted(components_dir.rglob("*.json")):
        if json_file.name == "catalog.json":
            continue
        data = json.loads(json_file.read_text(encoding="utf-8-sig"))
        rel = json_file.relative_to(components_dir).as_posix()
        full_by_mpn[data["mpn"]] = (rel, data)

    merged: list[dict[str, Any]] = []
    seen_mpns: set[str] = set()

    def _entry_from_full(rel: str, data: dict[str, Any]) -> dict[str, Any]:
        pins = data.get("pins") or []
        return {
            "mpn": data["mpn"],
            "manufacturer": data.get("manufacturer", ""),
            "family": data.get("family") or rel.split("/", 1)[0],
            "tier": data.get("verification_tier", "ai_extracted"),
            "role": data.get("role", ""),
            "package": data.get("package", ""),
            "symbol": data.get("symbol"),
            "footprint": data.get("footprint", ""),
            "datasheet_url": data.get("datasheet_url", ""),
            "datasheet_revision": data.get("datasheet_revision"),
            "datasheet_sha256": data.get("datasheet_sha256"),
            "pin_count": len(pins),
            "pins": pins,
            "ratings": data.get("ratings") or {},
            "reference_circuits": data.get("reference_circuits") or [],
            "schematic_guidelines": data.get("schematic_guidelines") or [],
            "pcb_guidelines": data.get("pcb_guidelines") or [],
            "file": f"data/components/{rel}",
            "github_url": f"https://github.com/{GITHUB_REPO}/blob/{GITHUB_BRANCH}/data/components/{rel}",
        }

    for entry in catalog_entries:
        mpn = str(entry.get("mpn", "")).strip()
        if not mpn or mpn in seen_mpns:
            continue
        seen_mpns.add(mpn)
        if mpn in full_by_mpn:
            rel, data = full_by_mpn[mpn]
            merged.append(_entry_from_full(rel, data))
        else:
            merged.append(
                {
                    "mpn": mpn,
                    "manufacturer": entry.get("manufacturer", ""),
                    "family": entry.get("family", ""),
                    "tier": "todo",
                    "role": entry.get("role", ""),
                    "package": entry.get("package", ""),
                    "symbol": entry.get("symbol"),
                    "footprint": entry.get("footprint", ""),
                    "datasheet_url": "",
                    "datasheet_revision": None,
                    "datasheet_sha256": None,
                    "pin_count": 0,
                    "pins": [],
                    "ratings": {},
                    "reference_circuits": [],
                    "schematic_guidelines": [],
                    "pcb_guidelines": [],
                    "file": None,
                    "github_url": None,
                }
            )

    for mpn, (rel, data) in sorted(full_by_mpn.items()):
        if mpn not in seen_mpns:
            merged.append(_entry_from_full(rel, data))

    tier_counts = Counter(e["tier"] for e in merged)
    family_counts = Counter(e["family"] for e in merged)
    merged.sort(key=lambda e: (e["tier"] == "todo", e["family"], e["mpn"].lower()))

    return {
        "meta": {
            "total": len(merged),
            "tiers": dict(tier_counts),
            "families": dict(sorted(family_counts.items())),
        },
        "entries": merged,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static GitHub Pages catalog site.")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "_site", help="Output directory.")
    parser.add_argument("--components-dir", type=Path, default=COMPONENTS_DIR)
    args = parser.parse_args()

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    index = build_index(args.components_dir)
    (out_dir / "components-index.json").write_text(
        json.dumps(index, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    print(
        f"Built catalog site in {out_dir}: {index['meta']['total']} entries "
        f"(tiers={index['meta']['tiers']})"
    )


if __name__ == "__main__":
    main()
