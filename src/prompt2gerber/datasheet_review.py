"""Side-by-side human review generator for extracted component definitions & reference circuits.

Displays verification discrepancies FIRST (Red errors, Amber warnings), followed by a
side-by-side view comparing the extracted pinout / `reference_circuits` JSON against
locally rendered PNG pages from the official datasheet PDF (kept in user cache, never
committed to git).
"""

from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from prompt2gerber.component_verify import (
    ComponentVerificationResult,
    VerificationFinding,
    verify_component,
)
from prompt2gerber.datasheet_extract import (
    DEFAULT_RENDER_DPI,
    RenderedPageResult,
    get_cached_renders_dir,
    render_datasheet_page_png,
)
from prompt2gerber.kicad.anchor_check import _iter_footprint_dirs
from prompt2gerber.kicad.discovery import find_kicad_cli, find_kicad_libraries
from prompt2gerber.schemas.component_db import (
    ComponentDefinition,
    _safe_filename,
    get_cached_datasheets_dir,
)

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


class ComponentReviewBundle(BaseModel):
    """Structured review payload with discrepancies first and rendered datasheet figures."""

    mpn: str
    status: Literal["green", "amber", "red"]
    verification_tier: str
    discrepancies: list[VerificationFinding] = Field(default_factory=list)
    cited_pages: list[int] = Field(default_factory=list)
    rendered_figures: list[RenderedPageResult] = Field(default_factory=list)
    render_warnings: list[str] = Field(default_factory=list)
    html_path: str | None = None
    component: dict[str, Any] = Field(default_factory=dict)


def _collect_cited_pages(comp: ComponentDefinition, max_pages: int = 6) -> list[int]:
    """Collect unique cited pages, prioritizing `reference_circuits` pages first."""
    pages: list[int] = []
    for rc in comp.reference_circuits:
        if rc.source.page not in pages:
            pages.append(rc.source.page)
    if comp.package_cite is not None and comp.package_cite.page not in pages:
        pages.append(comp.package_cite.page)
    for pin in comp.pins:
        if pin.cite is not None and pin.cite.page not in pages:
            pages.append(pin.cite.page)
    return pages[:max_pages]


def _render_review_html(
    comp: ComponentDefinition,
    verify_res: ComponentVerificationResult,
    discrepancies: list[VerificationFinding],
    rendered_figures: list[RenderedPageResult],
    render_warnings: list[str],
) -> str:
    """Build a self-contained, HTML-escaped side-by-side review page."""
    esc = html.escape
    status_color = {"green": "#15803d", "amber": "#b45309", "red": "#b91c1c"}[verify_res.status]

    # 1. Discrepancies banner (ALWAYS shown first)
    if discrepancies:
        disc_rows = []
        for f in discrepancies:
            badge_bg = {"error": "#fee2e2", "warning": "#fef3c7", "info": "#e0f2fe"}[f.severity]
            badge_fg = {"error": "#991b1b", "warning": "#92400e", "info": "#075985"}[f.severity]
            disc_rows.append(
                f"<li><span class='badge' style='background:{badge_bg};color:{badge_fg}'>"
                f"{esc(f.severity.upper())} / {esc(f.check)}</span> {esc(f.message)}</li>"
            )
        discrepancies_html = "<ul class='findings'>" + "".join(disc_rows) + "</ul>"
    else:
        discrepancies_html = "<p class='ok'>No discrepancies found. All deterministic checks passed.</p>"

    # 2. Pinout table
    pin_rows = []
    for p in comp.pins:
        cite_str = (
            f"p.{p.cite.page}" + (f" ({p.cite.figure})" if p.cite.figure else "")
            if p.cite is not None
            else "-"
        )
        pin_rows.append(
            "<tr>"
            f"<td><code>{esc(str(p.number))}</code></td>"
            f"<td><strong>{esc(p.name)}</strong></td>"
            f"<td>{esc(p.type)}</td>"
            f"<td>{esc(p.description or '')}</td>"
            f"<td>{esc(cite_str)}</td>"
            "</tr>"
        )
    pins_table_html = (
        "<table><thead><tr><th>Pin</th><th>Name</th><th>Type</th><th>Description</th><th>Cite</th></tr></thead>"
        f"<tbody>{''.join(pin_rows)}</tbody></table>"
        if pin_rows
        else "<p><em>No pins declared.</em></p>"
    )

    # 3. Structured reference circuits
    rc_blocks: list[str] = []
    for rc in comp.reference_circuits:
        src_label = f"p.{rc.source.page}"
        if rc.source.figure:
            src_label += f" — {rc.source.figure}"
        cond_str = ", ".join(f"{k}={v}" for k, v in sorted(rc.conditions.items())) or "-"
        parts_rows = "".join(
            "<tr>"
            f"<td><code>{esc(pt.ref)}</code></td>"
            f"<td>{esc(pt.kind)}</td>"
            f"<td><strong>{esc(pt.value)}</strong></td>"
            f"<td>{'required' if pt.required else 'optional'}</td>"
            f"<td>{esc(pt.notes or '')}</td>"
            "</tr>"
            for pt in rc.parts
        )
        nets_rows = "".join(
            "<tr>"
            f"<td><code>{esc(net.name)}</code></td>"
            f"<td><code>{esc(', '.join(net.connections))}</code></td>"
            "</tr>"
            for net in rc.nets
        )
        rc_blocks.append(
            "<div class='card'>"
            f"<h4>{esc(rc.id)}" + (f" — {esc(rc.title)}" if rc.title else "") + "</h4>"
            f"<p class='meta'><strong>Source:</strong> {esc(src_label)} | "
            f"<strong>Conditions:</strong> {esc(cond_str)}</p>"
            "<h5>Parts</h5>"
            "<table><thead><tr><th>Ref</th><th>Kind</th><th>Value</th><th>Req</th><th>Notes</th></tr></thead>"
            f"<tbody>{parts_rows}</tbody></table>"
            "<h5>Nets</h5>"
            "<table><thead><tr><th>Net</th><th>Connections</th></tr></thead>"
            f"<tbody>{nets_rows}</tbody></table>"
            "</div>"
        )
    rc_html = "".join(rc_blocks) if rc_blocks else "<p><em>No reference circuits declared.</em></p>"

    # 4. Rendered datasheet pages (right pane)
    fig_blocks: list[str] = []
    for warn in render_warnings:
        fig_blocks.append(f"<p class='warn'>{esc(warn)}</p>")
    for fig in rendered_figures:
        img_path = Path(fig.image_path)
        if img_path.is_file():
            b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
            fig_blocks.append(
                "<div class='card'>"
                f"<h4>Datasheet Page {fig.page} ({fig.dpi} DPI)</h4>"
                f"<img src='data:image/png;base64,{b64}' alt='Datasheet page {fig.page}' />"
                "</div>"
            )
    if not fig_blocks:
        fig_blocks.append(
            "<p class='meta'>No datasheet page renders available. "
            "Pass <code>--pdf</code> or fetch the datasheet with <code>prompt2gerber[extract]</code> installed.</p>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Component Review: {esc(comp.mpn)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #0f172a; }}
  header {{ display: flex; align-items: center; justify-content: space-between; border-bottom: 2px solid #cbd5e1; padding-bottom: 10px; margin-bottom: 16px; }}
  .status {{ padding: 4px 12px; border-radius: 999px; color: #fff; font-weight: 700; background: {status_color}; }}
  .banner {{ background: #fff; border: 1px solid #cbd5e1; border-left: 5px solid {status_color}; padding: 12px 16px; border-radius: 6px; margin-bottom: 16px; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; align-items: start; }}
  .pane {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; }}
  .card {{ border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px; margin-bottom: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 10px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 5px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; }}
  .badge {{ display: inline-block; padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 700; margin-right: 6px; }}
  .findings {{ margin: 8px 0 0; padding-left: 18px; }}
  .findings li {{ margin-bottom: 4px; font-size: 13px; }}
  .meta {{ font-size: 13px; color: #475569; }}
  .ok {{ color: #15803d; font-weight: 600; }}
  .warn {{ color: #b45309; font-size: 13px; }}
  img {{ max-width: 100%; height: auto; border: 1px solid #cbd5e1; border-radius: 4px; }}
  @media (max-width: 980px) {{ .grid {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
  <header>
    <div>
      <h1 style="margin:0">{esc(comp.mpn)} <small style="color:#64748b">({esc(comp.manufacturer)})</small></h1>
      <div class="meta">Package: <code>{esc(comp.package)}</code> | Footprint: <code>{esc(comp.footprint)}</code> | Symbol: <code>{esc(comp.symbol or '-')}</code></div>
    </div>
    <span class="status">{esc(verify_res.status.upper())}</span>
  </header>

  <section class="banner">
    <h2 style="margin:0 0 6px;font-size:16px">Discrepancies &amp; Verification Findings</h2>
    {discrepancies_html}
  </section>

  <div class="grid">
    <div class="pane">
      <h2>Extracted Definition</h2>
      <h3>Pins ({len(comp.pins)})</h3>
      {pins_table_html}
      <h3>Reference Circuits ({len(comp.reference_circuits)})</h3>
      {rc_html}
    </div>
    <div class="pane">
      <h2>Datasheet Figures (Cited Pages)</h2>
      {''.join(fig_blocks)}
    </div>
  </div>
</body>
</html>
"""


def build_component_review(
    comp: ComponentDefinition,
    *,
    workspace_dir: Path | None = None,
    datasheet_path: Path | None = None,
    render_figures: bool = True,
    dpi: int = DEFAULT_RENDER_DPI,
    write_html: bool = False,
    html_out: Path | None = None,
) -> ComponentReviewBundle:
    """Build a discrepancies-first human review bundle and optional side-by-side HTML page."""
    ws = Path(workspace_dir).resolve() if workspace_dir is not None else Path.cwd()
    fp_dirs = _iter_footprint_dirs(ws)
    libs = find_kicad_libraries(find_kicad_cli())
    has_kicad_libs = libs.footprints_dir is not None and libs.footprints_dir.is_dir()

    resolved_pdf: Path | None = (
        datasheet_path if datasheet_path is not None and datasheet_path.is_file() else None
    )
    if resolved_pdf is None:
        cached = get_cached_datasheets_dir() / f"{_safe_filename(comp.mpn)}.pdf"
        if cached.is_file() and cached.stat().st_size > 0:
            resolved_pdf = cached

    verify_res = verify_component(
        comp,
        fp_dirs=fp_dirs,
        has_kicad_libs=has_kicad_libs,
        workspace_dir=ws,
        datasheet_path=resolved_pdf,
    )
    discrepancies = sorted(
        verify_res.findings,
        key=lambda f: (_SEVERITY_ORDER.get(f.severity, 9), f.check, f.message),
    )

    cited_pages = _collect_cited_pages(comp)
    rendered_figures: list[RenderedPageResult] = []
    render_warnings: list[str] = []

    if render_figures and cited_pages:
        if resolved_pdf is None:
            render_warnings.append(
                "Datasheet PDF not cached locally; pass `--pdf` or run `components fetch-datasheet` "
                "to render cited pages side-by-side."
            )
        else:
            for page_num in cited_pages:
                try:
                    rendered_figures.append(
                        render_datasheet_page_png(resolved_pdf, page_num, dpi=dpi)
                    )
                except Exception as exc:  # noqa: BLE001
                    render_warnings.append(f"Could not render page {page_num}: {exc}")
                    break

    saved_html_path: str | None = None
    if write_html or html_out is not None:
        target_html = html_out or (
            get_cached_renders_dir() / f"{_safe_filename(comp.mpn)}_review.html"
        )
        target_html.parent.mkdir(parents=True, exist_ok=True)
        html_doc = _render_review_html(
            comp, verify_res, discrepancies, rendered_figures, render_warnings
        )
        target_html.write_text(html_doc, encoding="utf-8")
        saved_html_path = str(target_html)

    return ComponentReviewBundle(
        mpn=comp.mpn,
        status=verify_res.status,
        verification_tier=verify_res.verification_tier,
        discrepancies=discrepancies,
        cited_pages=cited_pages,
        rendered_figures=rendered_figures,
        render_warnings=render_warnings,
        html_path=saved_html_path,
        component=comp.model_dump(mode="json", exclude_none=True),
    )
