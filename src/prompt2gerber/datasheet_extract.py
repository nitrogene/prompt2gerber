"""Deterministic PDF datasheet extraction & local page-to-PNG rendering helpers.

All PDF parsing, section locating, table extraction, and page rendering live here so
both the CLI (`prompt2gerber components extract` / `render-page`) and the MCP server
(`datasheet_extract` / `datasheet_render_page`) share one tested implementation.

Optional dependencies (`pip install 'prompt2gerber[extract]'`):
- `pypdf`: page-level text extraction
- `pdfplumber`: structured table extraction
- `pypdfium2` (or system `pdftoppm`): local page-to-PNG rendering for the calling
  multimodal agent's native vision (no external vision LLM API, no copyrighted figures
  committed to git).
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from prompt2gerber.schemas.component_db import (
    DatasheetCitation,
    _safe_filename,
    get_cached_datasheets_dir,
)

SCANNED_PDF_MIN_AVG_CHARS = 80.0
DEFAULT_RENDER_DPI = 150
MAX_RENDER_DPI = 300

_SECTION_KEYWORDS: dict[str, tuple[tuple[str, int], ...]] = {
    "pinout": (
        ("pin configuration", 5),
        ("pin functions", 5),
        ("pin description", 5),
        ("pin assignment", 5),
        ("terminal functions", 5),
        ("pinout", 4),
        ("ball map", 4),
        ("pin list", 4),
        ("pin name", 2),
        ("pin no", 2),
    ),
    "package": (
        ("package outline", 5),
        ("package information", 5),
        ("mechanical data", 5),
        ("recommended land pattern", 5),
        ("land pattern", 4),
        ("package dimensions", 4),
        ("package drawing", 4),
        ("footprint", 2),
    ),
    "abs_max": (
        ("absolute maximum ratings", 6),
        ("maximum ratings", 4),
        ("esd ratings", 3),
        ("stress ratings", 3),
        ("storage temperature", 2),
    ),
    "operating": (
        ("recommended operating conditions", 6),
        ("electrical characteristics", 5),
        ("operating ratings", 4),
        ("dc characteristics", 3),
        ("supply voltage", 2),
    ),
    "typical_app": (
        ("typical application", 5),
        ("application circuit", 5),
        ("application information", 4),
        ("layout guidelines", 4),
        ("pcb layout", 4),
        ("layout example", 3),
        ("decoupling", 2),
    ),
    "ordering": (
        ("ordering information", 6),
        ("device comparison", 4),
        ("package option addendum", 4),
        ("orderable", 3),
        ("part marking", 3),
    ),
}

_PIN_NUM_HEADER_RE = re.compile(r"^(?:pin\s*(?:no\.?|#|number)?|no\.?|#|terminal|ball)$", re.IGNORECASE)
_PIN_NAME_HEADER_RE = re.compile(r"^(?:pin\s*name|name|symbol|signal|mnemonic)$", re.IGNORECASE)
_PIN_TYPE_HEADER_RE = re.compile(r"^(?:i/o|type|dir(?:ection)?|pin\s*type)$", re.IGNORECASE)
_PIN_DESC_HEADER_RE = re.compile(r"^(?:description|function|pin\s*function|notes?)$", re.IGNORECASE)
_VALID_PIN_NUM_RE = re.compile(r"^(?:\d{1,4}|[A-Z]{1,2}\d{1,2}|EP|EPAD|PAD|TAB|DAP)$", re.IGNORECASE)


class DatasheetPageHit(BaseModel):
    """A candidate PDF page matching a target datasheet section."""

    page: int = Field(ge=1)
    score: int
    matched_terms: list[str] = Field(default_factory=list)
    snippet: str = ""


class DatasheetPageMap(BaseModel):
    """Deterministic section-to-page map for a manufacturer PDF datasheet."""

    pdf_path: str
    sha256: str
    page_count: int
    avg_chars_per_page: float
    scanned_warning: bool = False
    sections: dict[str, list[DatasheetPageHit]] = Field(default_factory=dict)


class ExtractedTable(BaseModel):
    """Structured table extracted deterministically from a PDF page."""

    page: int = Field(ge=1)
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class ExtractedPinCandidate(BaseModel):
    """Candidate pin parsed deterministically from a datasheet pinout table."""

    number: str
    name: str
    type_hint: str | None = None
    description: str | None = None
    cite: DatasheetCitation


class DatasheetExtractReport(BaseModel):
    """Full deterministic extraction bundle ready for agent review and JSON drafting."""

    mpn: str | None = None
    pdf_path: str
    sha256: str
    page_count: int
    scanned_warning: bool = False
    page_map: DatasheetPageMap
    tables: list[ExtractedTable] = Field(default_factory=list)
    pin_candidates: list[ExtractedPinCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RenderedPageResult(BaseModel):
    """Metadata for a locally rendered PDF page PNG (never committed to git)."""

    pdf_path: str
    page: int = Field(ge=1)
    dpi: int
    image_path: str
    width_px: int | None = None
    height_px: int | None = None


def _compute_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_pdf_pages(pdf_path: Path) -> list[str]:
    """Extract 0-indexed page texts using optional `pypdf` (with `pdfplumber` fallback)."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF datasheet not found: {pdf_path}")

    pdf_reader_cls: Any = None
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        pdf_reader_cls = PdfReader
    except ImportError:
        pdf_reader_cls = None

    if pdf_reader_cls is not None:
        reader = pdf_reader_cls(str(pdf_path))
        return [(page.extract_text() or "") for page in reader.pages]

    pdfplumber_mod: Any = None
    try:
        import pdfplumber  # type: ignore[import-not-found]

        pdfplumber_mod = pdfplumber
    except ImportError:
        pdfplumber_mod = None

    if pdfplumber_mod is not None:
        with pdfplumber_mod.open(str(pdf_path)) as pdf:
            return [(page.extract_text() or "") for page in pdf.pages]

    raise RuntimeError(
        "PDF text extraction requires optional dependencies (`pypdf` or `pdfplumber`). "
        "Install with: pip install 'prompt2gerber[extract]'"
    )


def _clean_snippet(text: str, max_chars: int = 240) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 3].rstrip() + "..."


def locate_datasheet_sections(
    pdf_path: Path,
    *,
    pages_text: list[str] | None = None,
    top_k: int = 5,
) -> DatasheetPageMap:
    """Locate candidate pages for pinout, package, ratings, typical app, and ordering info."""
    pages = pages_text if pages_text is not None else extract_pdf_pages(pdf_path)
    sha256 = _compute_file_sha256(pdf_path) if pdf_path.is_file() else ""
    page_count = len(pages)
    total_chars = sum(len(p.strip()) for p in pages)
    avg_chars = round(total_chars / page_count, 1) if page_count > 0 else 0.0
    scanned_warning = page_count > 0 and avg_chars < SCANNED_PDF_MIN_AVG_CHARS

    sections: dict[str, list[DatasheetPageHit]] = {}
    for sec_name, kw_weights in _SECTION_KEYWORDS.items():
        hits: list[DatasheetPageHit] = []
        for idx, raw_text in enumerate(pages, start=1):
            low = re.sub(r"\s+", " ", raw_text).lower()
            score = 0
            matched: list[str] = []
            for term, weight in kw_weights:
                if term in low:
                    score += weight
                    matched.append(term)
            if score > 0:
                hits.append(
                    DatasheetPageHit(
                        page=idx,
                        score=score,
                        matched_terms=matched,
                        snippet=_clean_snippet(raw_text),
                    )
                )
        hits.sort(key=lambda h: (-h.score, h.page))
        sections[sec_name] = hits[:top_k]

    return DatasheetPageMap(
        pdf_path=str(pdf_path),
        sha256=sha256,
        page_count=page_count,
        avg_chars_per_page=avg_chars,
        scanned_warning=scanned_warning,
        sections=sections,
    )


def _normalize_cell(cell: Any) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", str(cell)).strip()


def extract_tables_from_pages(
    pdf_path: Path,
    pages: list[int],
    *,
    max_tables: int = 12,
) -> tuple[list[ExtractedTable], list[str]]:
    """Extract structured tables from 1-indexed PDF pages using optional `pdfplumber`."""
    warnings: list[str] = []
    if not pages:
        return [], warnings

    try:
        import pdfplumber  # type: ignore[import-not-found]
    except ImportError:
        warnings.append(
            "Optional `pdfplumber` not installed; skipping deterministic table extraction "
            "(install with `pip install 'prompt2gerber[extract]'`)."
        )
        return [], warnings

    tables: list[ExtractedTable] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        total_pages = len(pdf.pages)
        for page_num in sorted(set(pages)):
            if page_num < 1 or page_num > total_pages:
                warnings.append(f"Requested page {page_num} out of range (1..{total_pages}).")
                continue
            raw_tables = pdf.pages[page_num - 1].extract_tables() or []
            for raw_tbl in raw_tables:
                cleaned_rows = [
                    [_normalize_cell(c) for c in row]
                    for row in raw_tbl
                    if row and any(_normalize_cell(c) for c in row)
                ]
                if len(cleaned_rows) < 2:
                    continue
                headers = cleaned_rows[0]
                body = cleaned_rows[1:]
                tables.append(ExtractedTable(page=page_num, headers=headers, rows=body))
                if len(tables) >= max_tables:
                    return tables, warnings
    return tables, warnings


def parse_pin_candidates_from_tables(tables: list[ExtractedTable]) -> list[ExtractedPinCandidate]:
    """Deterministically parse candidate pin rows with page citations from extracted tables."""
    candidates: list[ExtractedPinCandidate] = []
    seen_nums: set[str] = set()

    for tbl in tables:
        num_idx: int | None = None
        name_idx: int | None = None
        type_idx: int | None = None
        desc_idx: int | None = None

        for idx, hdr in enumerate(tbl.headers):
            h = hdr.strip()
            if num_idx is None and _PIN_NUM_HEADER_RE.match(h):
                num_idx = idx
            elif name_idx is None and _PIN_NAME_HEADER_RE.match(h):
                name_idx = idx
            elif type_idx is None and _PIN_TYPE_HEADER_RE.match(h):
                type_idx = idx
            elif desc_idx is None and _PIN_DESC_HEADER_RE.match(h):
                desc_idx = idx

        body_rows = tbl.rows
        if (num_idx is None or name_idx is None) and tbl.rows:
            # Handle TI-style 2-row merged headers, e.g.:
            #   headers=['PIN', '', 'I/O', 'DESCRIPTION'], rows[0]=['NO.', 'NAME', '', '']
            sub_hdr = tbl.rows[0]
            sub_num = num_idx
            sub_name = name_idx
            sub_type = type_idx
            sub_desc = desc_idx
            max_cols = max(len(tbl.headers), len(sub_hdr))
            for idx in range(max_cols):
                h_top = tbl.headers[idx].strip() if idx < len(tbl.headers) else ""
                h_sub = sub_hdr[idx].strip() if idx < len(sub_hdr) else ""
                for candidate_h in (h_sub, h_top):
                    if not candidate_h:
                        continue
                    if sub_num is None and _PIN_NUM_HEADER_RE.match(candidate_h):
                        sub_num = idx
                    elif sub_name is None and _PIN_NAME_HEADER_RE.match(candidate_h):
                        sub_name = idx
                    elif sub_type is None and _PIN_TYPE_HEADER_RE.match(candidate_h):
                        sub_type = idx
                    elif sub_desc is None and _PIN_DESC_HEADER_RE.match(candidate_h):
                        sub_desc = idx
            if sub_num is not None and sub_name is not None:
                num_idx, name_idx, type_idx, desc_idx = sub_num, sub_name, sub_type, sub_desc
                body_rows = tbl.rows[1:]

        if num_idx is None or name_idx is None:
            continue

        for row in body_rows:
            if max(num_idx, name_idx) >= len(row):
                continue
            raw_num = row[num_idx].strip()
            raw_name = row[name_idx].strip()
            if not raw_num or not raw_name:
                continue
            # Support comma-separated pin numbers in a single row (e.g. "2, 4" -> GND)
            pin_tokens = [tok.strip() for tok in re.split(r"[,;/\s]+", raw_num) if tok.strip()]
            if not pin_tokens or not all(_VALID_PIN_NUM_RE.match(t) for t in pin_tokens):
                continue

            type_hint = row[type_idx].strip() if type_idx is not None and type_idx < len(row) and row[type_idx].strip() else None
            desc = row[desc_idx].strip() if desc_idx is not None and desc_idx < len(row) and row[desc_idx].strip() else None
            quote_parts = [raw_num, raw_name]
            if desc:
                quote_parts.append(desc[:120])
            quote = " ".join(quote_parts)

            for pnum in pin_tokens:
                if pnum in seen_nums:
                    continue
                seen_nums.add(pnum)
                candidates.append(
                    ExtractedPinCandidate(
                        number=pnum,
                        name=raw_name,
                        type_hint=type_hint,
                        description=desc,
                        cite=DatasheetCitation(page=tbl.page, quote=quote),
                    )
                )

    return candidates


def extract_datasheet_info(
    pdf_path: Path,
    *,
    mpn: str | None = None,
    pages: list[int] | None = None,
    max_tables: int = 12,
) -> DatasheetExtractReport:
    """Run deterministic section locating, table extraction, and pin candidate parsing."""
    pages_text = extract_pdf_pages(pdf_path)
    page_map = locate_datasheet_sections(pdf_path, pages_text=pages_text)
    warnings: list[str] = []
    if page_map.scanned_warning:
        warnings.append(
            f"Low text density ({page_map.avg_chars_per_page} chars/page): PDF appears scanned/image-only. "
            "Use `datasheet_render_page` to inspect key pages visually or run OCR."
        )

    target_pages: list[int]
    if pages is not None:
        target_pages = pages
    else:
        chosen: list[int] = []
        for sec in ("pinout", "abs_max", "operating"):
            for hit in page_map.sections.get(sec, [])[:2]:
                if hit.page not in chosen:
                    chosen.append(hit.page)
        target_pages = chosen[:6]

    tables, tbl_warnings = extract_tables_from_pages(
        pdf_path, target_pages, max_tables=max_tables
    )
    warnings.extend(tbl_warnings)
    pin_candidates = parse_pin_candidates_from_tables(tables)

    return DatasheetExtractReport(
        mpn=mpn,
        pdf_path=str(pdf_path),
        sha256=page_map.sha256,
        page_count=page_map.page_count,
        scanned_warning=page_map.scanned_warning,
        page_map=page_map,
        tables=tables,
        pin_candidates=pin_candidates,
        warnings=warnings,
    )


def get_cached_renders_dir() -> Path:
    """Return user cache directory for local datasheet page PNG renders (outside git)."""
    return get_cached_datasheets_dir() / "renders"


def render_datasheet_page_png(
    pdf_path: Path,
    page: int,
    *,
    output_dir: Path | None = None,
    dpi: int = DEFAULT_RENDER_DPI,
) -> RenderedPageResult:
    """Render a single 1-indexed PDF page to PNG locally for the calling agent's native vision."""
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF datasheet not found: {pdf_path}")
    if page < 1:
        raise ValueError(f"Page number must be >= 1 (got {page}).")
    clamped_dpi = max(72, min(int(dpi), MAX_RENDER_DPI))

    out_dir = output_dir or get_cached_renders_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename(pdf_path.stem) or "datasheet"
    out_png = out_dir / f"{stem}_p{page}_dpi{clamped_dpi}.png"

    # Backend 1: pypdfium2 (pure optional Python extra)
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except ImportError:
        pdfium = None

    if pdfium is not None:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page > len(doc):
                raise ValueError(f"Page {page} out of range (PDF has {len(doc)} page(s)).")
            pdf_page = doc[page - 1]
            bitmap = pdf_page.render(scale=clamped_dpi / 72.0)
            pil_img = bitmap.to_pil()
            pil_img.save(out_png, format="PNG")
            width_px, height_px = pil_img.size
            return RenderedPageResult(
                pdf_path=str(pdf_path),
                page=page,
                dpi=clamped_dpi,
                image_path=str(out_png),
                width_px=width_px,
                height_px=height_px,
            )
        finally:
            doc.close()

    # Backend 2: system `pdftoppm` (poppler-utils) fallback
    pdftoppm_bin = shutil.which("pdftoppm")
    if pdftoppm_bin:
        with tempfile.TemporaryDirectory() as tmpdir:
            prefix = Path(tmpdir) / "page"
            proc = subprocess.run(
                [
                    pdftoppm_bin,
                    "-png",
                    "-r",
                    str(clamped_dpi),
                    "-f",
                    str(page),
                    "-l",
                    str(page),
                    str(pdf_path),
                    str(prefix),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            generated = sorted(Path(tmpdir).glob("page-*.png"))
            if proc.returncode != 0 or not generated:
                raise RuntimeError(
                    f"pdftoppm failed on page {page}: {proc.stderr.strip() or 'no output generated'}"
                )
            shutil.copy2(generated[0], out_png)
            return RenderedPageResult(
                pdf_path=str(pdf_path),
                page=page,
                dpi=clamped_dpi,
                image_path=str(out_png),
            )

    raise RuntimeError(
        "Local PDF page rendering requires `pypdfium2` (`pip install 'prompt2gerber[extract]'`) "
        "or system `pdftoppm` (poppler-utils)."
    )


def crosscheck_easyeda2kicad(lcsc_id: str, *, timeout_sec: int = 20) -> dict[str, Any]:
    """Optional external cross-check invoking `easyeda2kicad` CLI if installed on PATH.

    Strictly invoked as an external subprocess (AGPL-3.0 boundary); output is a
    cross-check hint only and never authoritative proof.
    """
    clean_id = lcsc_id.strip().upper()
    if not re.match(r"^C\d{3,10}$", clean_id):
        raise ValueError(f"Invalid LCSC part ID '{lcsc_id}' (expected format 'C12345').")

    binary = shutil.which("easyeda2kicad")
    if not binary:
        return {
            "available": False,
            "lcsc_id": clean_id,
            "warning": "Optional external CLI `easyeda2kicad` not found on PATH.",
        }

    with tempfile.TemporaryDirectory() as tmpdir:
        out_base = Path(tmpdir) / clean_id
        proc = subprocess.run(
            [binary, "--symbol", "--lcsc_id", clean_id, "--output", str(out_base)],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_sec,
        )
        if proc.returncode != 0:
            return {
                "available": True,
                "ok": False,
                "lcsc_id": clean_id,
                "error": (proc.stderr or proc.stdout).strip()[:400],
            }
        sym_files = sorted(Path(tmpdir).glob("*.kicad_sym"))
        pin_pairs: list[dict[str, str]] = []
        if sym_files:
            sym_text = sym_files[0].read_text(encoding="utf-8", errors="ignore")
            for match in re.finditer(
                r'\(pin\s+\w+\s+\w+.*?\(name\s+"([^"]+)".*?\(number\s+"([^"]+)"',
                sym_text,
                flags=re.DOTALL,
            ):
                pin_pairs.append({"number": match.group(2), "name": match.group(1)})
        return {
            "available": True,
            "ok": True,
            "lcsc_id": clean_id,
            "pins": pin_pairs,
            "note": "External community cross-check only; always verify against official datasheet.",
        }


def resolve_datasheet_pdf(
    *,
    mpn: str | None = None,
    pdf_path: Path | None = None,
    workspace_dir: Path | None = None,
) -> tuple[Path, str | None]:
    """Resolve a local PDF path or cached/downloaded MPN datasheet."""
    if pdf_path is not None:
        resolved = Path(pdf_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"PDF datasheet not found: {resolved}")
        return resolved, mpn.strip() if mpn else None

    if mpn:
        clean_mpn = mpn.strip()
        cached = get_cached_datasheets_dir() / f"{_safe_filename(clean_mpn)}.pdf"
        if cached.is_file() and cached.stat().st_size > 0:
            return cached, clean_mpn
        from prompt2gerber.component_lookup import fetch_datasheet_secure

        ds = fetch_datasheet_secure(mpn=clean_mpn, workspace_dir=workspace_dir)
        return Path(ds.local_path), ds.mpn or clean_mpn

    raise ValueError("Provide either `mpn` or `pdf_path` to locate the datasheet PDF.")

