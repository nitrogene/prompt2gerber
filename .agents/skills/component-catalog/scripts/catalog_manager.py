"""Repository catalog manager for `data/components/` (`catalog.json` + `README.md`)."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from prompt2gerber.kicad.indexer import get_or_build_kicad_index, search_kicad_index
from prompt2gerber.kicad.pcb_adapter import find_kicad_cli, find_kicad_libraries
from prompt2gerber.schemas.component_db import ComponentDefinition, load_component_db

FAMILIES: list[tuple[str, str]] = [
    ("mcu-wireless", "Microcontrollers, SoCs and wireless modules"),
    ("power", "Power management, regulators and battery charging"),
    ("analog", "Analog amplifiers, comparators, ADCs and DACs"),
    ("logic", "Digital logic, buffers, counters and interface logic"),
    ("drivers-switches", "Transistors, MOSFETs, motor drivers and power switches"),
    ("comms-interface", "Wired and wireless communication, USB, CAN and serial"),
    ("sensors", "Sensors and sensor interfaces"),
    ("memory-timing", "Memory, clocks, timing and real-time clock ICs"),
    ("protection-isolation", "Diodes, protection, isolation and optocouplers"),
    ("audio-display", "Displays, LED drivers, audio and user-interface ICs"),
]
FAMILY_SLUGS = {slug for slug, _ in FAMILIES}
FAMILY_TITLES = dict(FAMILIES)

REPO_ROOT = Path(__file__).resolve().parents[4]
COMPONENTS_DIR = REPO_ROOT / "data" / "components"
CATALOG_JSON = COMPONENTS_DIR / "catalog.json"
README_MD = COMPONENTS_DIR / "README.md"


def _load_catalog() -> list[dict[str, Any]]:
    if not CATALOG_JSON.is_file():
        return []
    raw = json.loads(CATALOG_JSON.read_text(encoding="utf-8"))
    return list(raw.get("entries", []))


def _save_catalog(entries: list[dict[str, Any]]) -> None:
    payload = {
        "schema_version": 1,
        "families": [{"slug": s, "title": t} for s, t in FAMILIES],
        "entries": entries,
    }
    CATALOG_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


MPN_ALIASES = {
    "esp32-s3-wroom-1": "esp32-s3-wroom-1-n16r2",
}


def _resolve_status(
    mpn: str,
    db: dict[str, ComponentDefinition],
    db_lower: dict[str, ComponentDefinition],
) -> tuple[str, ComponentDefinition | None]:
    low = mpn.lower()
    comp = db.get(mpn) or db_lower.get(low) or db_lower.get(MPN_ALIASES.get(low, ""))
    if comp is None:
        return "To Do", None
    label_map = {
        "hardware_verified": "Hardware Verified",
        "human_verified": "Verified",
        "cross_verified": "Cross-Verified",
        "ai_extracted": "IA Extracted",
    }
    return label_map.get(comp.verification_tier, "IA Extracted"), comp


def sync_readme() -> Path:
    """Regenerate `data/components/README.md` from `catalog.json` and `data/components/*/*.json`."""
    entries = _load_catalog()
    db = load_component_db([COMPONENTS_DIR])
    db_lower = {k.lower(): v for k, v in db.items()}

    # Ensure every existing JSON in data/components/<family>/ is also represented in catalog.json
    known_low = {e["mpn"].lower() for e in entries} | set(MPN_ALIASES.values())
    for mpn, comp in sorted(db.items()):
        if mpn.lower() not in known_low:
            entries.append(
                {
                    "mpn": comp.mpn,
                    "manufacturer": comp.manufacturer,
                    "family": comp.family or "mcu-wireless",
                }
            )
            known_low.add(mpn.lower())
    _save_catalog(entries)

    counts = {"Verified": 0, "IA Extracted": 0, "To Do": 0}
    rows_by_family: dict[str, list[tuple[str, str, str, str]]] = {s: [] for s, _ in FAMILIES}
    file_by_mpn = {
        json.loads(p.read_text(encoding="utf-8")).get("mpn", "").lower(): p.relative_to(COMPONENTS_DIR).as_posix()
        for p in sorted(COMPONENTS_DIR.rglob("*.json"))
        if p.name != "catalog.json"
    }
    for entry in entries:
        mpn = str(entry["mpn"])
        mfg = str(entry.get("manufacturer", ""))
        fam = str(entry.get("family", "mcu-wireless"))
        status, comp = _resolve_status(mpn, db, db_lower)
        counts[status] += 1
        if comp is not None:
            entry["status"] = "verified" if comp.verification_tier != "ai_extracted" else "ia_extracted"
            entry["role"] = comp.role
            entry["package"] = comp.package
            entry["footprint"] = comp.footprint
            entry["symbol"] = comp.symbol
            entry["file"] = file_by_mpn.get(comp.mpn.lower())
        else:
            entry["status"] = "todo"
            entry.pop("role", None)
            entry.pop("package", None)
            entry.pop("footprint", None)
            entry.pop("symbol", None)
            entry.pop("file", None)
        fp_str = f"`{comp.footprint}`" if comp is not None else "—"
        rows_by_family.setdefault(fam, []).append((mpn, mfg, status, fp_str))
    _save_catalog(entries)

    total = sum(counts.values())
    lines = [
        "# Component Database Catalog",
        "",
        "Generated automatically from `catalog.json` and `data/components/<family>/*.json`.",
        "",
        f"**Total:** `{total}` components — "
        f"**Verified:** `{counts['Verified']}` · "
        f"**IA Extracted:** `{counts['IA Extracted']}` · "
        f"**To Do:** `{counts['To Do']}`",
        "",
        "| Family | Verified | IA Extracted | To Do | Total |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for slug, title in FAMILIES:
        frows = rows_by_family.get(slug, [])
        v_cnt = sum(1 for _, _, st, _ in frows if st == "Verified")
        i_cnt = sum(1 for _, _, st, _ in frows if st == "IA Extracted")
        t_cnt = sum(1 for _, _, st, _ in frows if st == "To Do")
        lines.append(
            f"| [{title}](#{slug}) (`{slug}/`) | {v_cnt} | {i_cnt} | {t_cnt} | {len(frows)} |"
        )

    for slug, title in FAMILIES:
        frows = rows_by_family.get(slug, [])
        lines.extend(["", f"## {title} (`{slug}`)", ""])
        lines.append("| MPN | Manufacturer | Status | Footprint |")
        lines.append("| :--- | :--- | :---: | :--- |")
        for mpn, mfg, status, fp_str in frows:
            lines.append(f"| `{mpn}` | {mfg} | {status} | {fp_str} |")

    README_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return README_MD


def init_from_md(md_path: Path) -> None:
    """Seed `catalog.json` from a 10-family Markdown catalog and regenerate `README.md`."""
    text = md_path.read_text(encoding="utf-8")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    cur_family = "mcu-wireless"

    for line in text.splitlines():
        h_match = re.match(r"^###\s+(\d+)\.\s+", line)
        if h_match:
            idx = int(h_match.group(1)) - 1
            if 0 <= idx < len(FAMILIES):
                cur_family = FAMILIES[idx][0]
            continue
        r_match = re.match(r"^\|\s*\d+\s*\|\s*`([^`]+)`\s*\|\s*([^|]+?)\s*\|", line)
        if r_match:
            mpn = r_match.group(1).strip()
            mfg = r_match.group(2).strip()
            if mpn.lower() not in seen:
                seen.add(mpn.lower())
                entries.append({"mpn": mpn, "manufacturer": mfg, "family": cur_family})

    _save_catalog(entries)
    sync_readme()
    print(f"Initialized {CATALOG_JSON} with {len(entries)} entries and regenerated {README_MD}.")


def add_component(mpn: str, manufacturer: str, family: str) -> None:
    """Add a new `To Do` component to `catalog.json` and regenerate `README.md`."""
    if family not in FAMILY_SLUGS:
        raise ValueError(f"Unknown family '{family}'. Expected one of {sorted(FAMILY_SLUGS)}")
    entries = _load_catalog()
    if any(e["mpn"].lower() == mpn.lower() for e in entries):
        print(f"Component '{mpn}' already in catalog.json.")
    else:
        entries.append({"mpn": mpn, "manufacturer": manufacturer, "family": family})
        _save_catalog(entries)
        print(f"Added '{mpn}' ({manufacturer}, {family}) as To Do.")
    sync_readme()


def next_todos(limit: int, family: str | None) -> None:
    """Print the next `limit` To Do components along with KiCad 10 symbol/footprint hints."""
    entries = _load_catalog()
    db = load_component_db([COMPONENTS_DIR])
    db_lower = {k.lower(): v for k, v in db.items()}
    idx = get_or_build_kicad_index()

    selected: list[dict[str, Any]] = []
    for entry in entries:
        if family and entry.get("family") != family:
            continue
        status, _ = _resolve_status(str(entry["mpn"]), db, db_lower)
        if status == "To Do":
            selected.append(entry)
            if len(selected) >= limit:
                break

    print(f"Next {len(selected)} To Do components:")
    for item in selected:
        mpn = item["mpn"]
        matches = search_kicad_index(idx, query=mpn, kind="all", limit=3)
        syms = matches.get("symbols", [])
        fps = matches.get("footprints", [])
        print(
            f"- {mpn} | {item['manufacturer']} | family={item['family']} | "
            f"kicad_syms={syms[:2]} | kicad_fps={fps[:2]}"
        )


def render_footprint(fp_id: str, out_png: Path) -> None:
    """Render a standalone 3D PNG preview for a KiCad footprint (`Lib:Name`)."""
    kicad_cli = find_kicad_cli()
    if kicad_cli is None:
        raise RuntimeError("kicad-cli not found.")
    libs = find_kicad_libraries(kicad_cli)
    if libs.footprints_dir is None or ":" not in fp_id:
        raise RuntimeError("KiCad footprint library or Lib:Name format missing.")

    lib_n, fp_n = fp_id.split(":", 1)
    fp_dirs = [REPO_ROOT / "data" / "footprints", libs.footprints_dir]
    mod_path = None
    for base in fp_dirs:
        cand = base / f"{lib_n}.pretty" / f"{fp_n}.kicad_mod"
        if cand.is_file():
            mod_path = cand
            break
    if mod_path is None:
        raise FileNotFoundError(f"Footprint '{fp_id}' not found in {fp_dirs}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pcb = tmp_dir / "fp_preview.kicad_pcb"
        # Minimal 30x30mm board with the single footprint centered at (15, 15)
        mod_txt = mod_path.read_text(encoding="utf-8")
        mod_txt = re.sub(r'\(footprint\s+"[^"]+"', f'(footprint "{fp_id}" (at 15 15)', mod_txt, count=1)
        pcb_txt = (
            '(kicad_pcb (version 20240108) (generator "p2g")\n'
            '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) (37 "F.SilkS" user) (44 "Edge.Cuts" user))\n'
            '  (gr_rect (start 0 0) (end 30 30) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))\n'
            f"  {mod_txt}\n"
            ")\n"
        )
        pcb.write_text(pcb_txt, encoding="utf-8")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [str(kicad_cli), "pcb", "render", "--side", "top", "--perspective", "--output", str(out_png), str(pcb)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        print(f"Rendered {fp_id} -> {out_png}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage data/components catalog and README.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-from-md")
    p_init.add_argument("md_path", type=Path)

    p_add = sub.add_parser("add")
    p_add.add_argument("mpn")
    p_add.add_argument("--manufacturer", required=True)
    p_add.add_argument("--family", required=True, choices=sorted(FAMILY_SLUGS))

    p_next = sub.add_parser("next")
    p_next.add_argument("limit", type=int, nargs="?", default=10)
    p_next.add_argument("--family", default=None)

    sub.add_parser("sync-readme")

    p_ren = sub.add_parser("render-fp")
    p_ren.add_argument("footprint")
    p_ren.add_argument("--out", type=Path, default=Path("fp_preview.png"))

    args = parser.parse_args()
    if args.cmd == "init-from-md":
        init_from_md(args.md_path)
    elif args.cmd == "add":
        add_component(args.mpn, args.manufacturer, args.family)
    elif args.cmd == "next":
        next_todos(args.limit, args.family)
    elif args.cmd == "sync-readme":
        out = sync_readme()
        print(f"Synchronized {out}")
    elif args.cmd == "render-fp":
        render_footprint(args.footprint, args.out)


if __name__ == "__main__":
    main()
