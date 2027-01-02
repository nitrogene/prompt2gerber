"""Provider-agnostic component lookup, package-to-footprint resolution, and secure datasheet fetching."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, Protocol

from platformdirs import user_cache_dir
from pydantic import BaseModel, Field

from prompt2gerber.kicad.indexer import get_or_build_kicad_index
from prompt2gerber.schemas.component_db import (
    _safe_filename,
    get_cached_datasheets_dir,
    load_component_db,
    search_component_catalog,
)

DEFAULT_LOOKUP_CACHE_TTL_SEC = 24 * 3600
DEFAULT_DATASHEET_MAX_BYTES = 30 * 1024 * 1024
DEFAULT_API_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_HTTP_TIMEOUT_SEC = 12
JLCSEARCH_API_URL = "https://jlcsearch.tscircuit.com/api/search"


class SupplierOffer(BaseModel):
    """Normalized commercial offer from any component supplier."""

    supplier: str
    sku: str | None = None
    stock: int | None = None
    unit_price_usd: float | None = None
    tier: str | None = None
    url: str | None = None


class FootprintResolution(BaseModel):
    """Result of resolving a component's package to a KiCad footprint."""

    status: Literal["kicad_exact", "kicad_candidates", "datasheet_required"]
    normalized_package: str | None = None
    recommended_footprint: str | None = None
    candidates: list[str] = Field(default_factory=list)
    note: str | None = None


class ComponentLookupResult(BaseModel):
    """Provider-agnostic component metadata returned by `component_lookup`."""

    mpn: str
    manufacturer: str = ""
    description: str = ""
    package: str | None = None
    lifecycle: Literal["active", "nrnd", "obsolete", "unknown"] = "unknown"
    is_complex: bool = True
    datasheet_url: str | None = None
    specs: dict[str, Any] = Field(default_factory=dict)
    offers: list[SupplierOffer] = Field(default_factory=list)
    local_db_status: Literal["verified", "ia_extracted", "todo", "none"] = "none"
    local_symbol: str | None = None
    local_footprint: str | None = None
    footprint_resolution: FootprintResolution = Field(
        default_factory=lambda: FootprintResolution(status="datasheet_required")
    )
    sources: list[str] = Field(default_factory=list)


class ComponentLookupResponse(BaseModel):
    """Structured response returned by `lookup_components`."""

    query: str
    providers_queried: list[str] = Field(default_factory=list)
    provider_warnings: list[str] = Field(default_factory=list)
    results: list[ComponentLookupResult] = Field(default_factory=list)


class DatasheetFetchResult(BaseModel):
    """Result of securely downloading and validating a manufacturer PDF datasheet."""

    mpn: str | None = None
    url: str
    local_path: str
    size_bytes: int
    sha256: str
    cached: bool
    valid_pdf: bool
    page_count: int | None = None


class ComponentProvider(Protocol):
    """Abstract interface implemented by local and external component search providers."""

    name: str

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        """Search this provider and return normalized component results."""
        ...


_PASSIVE_IMPERIAL_METRIC: dict[str, str] = {
    "0201": "0201_0603Metric",
    "0402": "0402_1005Metric",
    "0603": "0603_1608Metric",
    "0805": "0805_2012Metric",
    "1206": "1206_3216Metric",
    "1210": "1210_3225Metric",
    "2010": "2010_5025Metric",
    "2512": "2512_6332Metric",
}

_SIMPLE_DISCRETE_FOOTPRINTS: dict[str, str] = {
    "SOD-123": "Diode_SMD:D_SOD-123",
    "SOD-123F": "Diode_SMD:D_SOD-123F",
    "SOD-323": "Diode_SMD:D_SOD-323",
    "SOD-523": "Diode_SMD:D_SOD-523",
    "SMA": "Diode_SMD:D_SMA",
    "DO-214AC": "Diode_SMD:D_SMA",
    "SMB": "Diode_SMD:D_SMB",
    "DO-214AA": "Diode_SMD:D_SMB",
    "SMC": "Diode_SMD:D_SMC",
    "DO-214AB": "Diode_SMD:D_SMC",
    "SOT-23": "Package_TO_SOT_SMD:SOT-23",
    "SOT-23-3": "Package_TO_SOT_SMD:SOT-23",
    "SOT-323": "Package_TO_SOT_SMD:SOT-323_SC-70",
    "SC-70": "Package_TO_SOT_SMD:SOT-323_SC-70",
    "SOT-223": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
}

_SIMPLE_KEYWORDS = (
    "resistor",
    "capacitor",
    "mlcc",
    "ceramic cap",
    "inductor",
    "ferrite",
    "bead",
    "led",
    "diode",
    "schottky",
    "zener",
    "tvs",
    "mosfet",
    "transistor",
    "bjt",
)

_COMPLEX_KEYWORDS = (
    "mcu",
    "microcontroller",
    "soc",
    "fpga",
    "regulator",
    "buck",
    "boost",
    "ldo",
    "transceiver",
    "driver",
    "adc",
    "dac",
    "op-amp",
    "opamp",
    "amplifier",
    "sensor",
    "memory",
    "flash",
    "eeprom",
    "rtc",
    "codec",
    "usb",
    "can",
    "ethernet",
    "connector",
    "header",
    "module",
    "oscillator",
    "crystal",
    "ic",
)


def normalize_package(raw_package: str | None) -> str | None:
    """Normalize heterogeneous supplier package strings (e.g. `8-SOIC`, `0603 (1608 Metric)`)."""
    if not raw_package:
        return None
    text = raw_package.strip()
    if not text:
        return None

    # Strip parenthetical metric or dimension suffixes like "(1608 Metric)" or "(3.9x4.9mm)"
    cleaned = re.sub(r"\([^)]*\)", "", text).strip()
    upper = re.sub(r"\s+", "-", cleaned.upper()).strip("-_")
    if not upper:
        return None

    # Imperial 4-digit SMD chip codes (0201..2512)
    m_chip = re.match(r"^(?:R|C|L|LED)?[-_]?((?:0201|0402|0603|0805|1206|1210|2010|2512))$", upper)
    if m_chip:
        return m_chip.group(1)

    # Reverse pin-prefix notation like "8-SOIC", "16-TSSOP", "24-QFN" -> "SOIC-8", "TSSOP-16", "QFN-24"
    m_rev = re.match(r"^(\d+)[-_](SOIC|SOP|SSOP|TSSOP|MSOP|QFN|LQFP|TQFP|QFP|DFN|DIP|BGA)(.*)$", upper)
    if m_rev:
        return f"{m_rev.group(2)}-{m_rev.group(1)}{m_rev.group(3)}"

    # Compact notation like "SO8", "SOIC8", "SOP8", "SOT23-5", "SOD123"
    m_so = re.match(r"^(?:SO|SOIC)[-_]?(\d+)(.*)$", upper)
    if m_so:
        return f"SOIC-{m_so.group(1)}{m_so.group(2)}"
    m_sot = re.match(r"^SOT[-_]?(\d+)(.*)$", upper)
    if m_sot:
        return f"SOT-{m_sot.group(1)}{m_sot.group(2)}"
    m_sod = re.match(r"^SOD[-_]?(\d+)(.*)$", upper)
    if m_sod:
        return f"SOD-{m_sod.group(1)}{m_sod.group(2)}"

    return upper


def _infer_passive_kind(description: str, mpn: str) -> str | None:
    """Infer passive/discrete KiCad prefix (`R`, `C`, `L`, `LED`, `D`) from description/MPN."""
    blob = f"{description} {mpn}".lower()
    if any(tok in blob for tok in ("resistor", "ohm", "ω", "res ")):
        return "R"
    if any(tok in blob for tok in ("capacitor", "mlcc", "uf", "nf", "pf", "µf", "cap ")):
        return "C"
    if any(tok in blob for tok in ("inductor", "ferrite", "bead", "choke", "uh", "nh", "µh")):
        return "L"
    if "led" in re.findall(r"[a-z0-9]+", blob):
        return "LED"
    if any(tok in blob for tok in ("diode", "schottky", "zener", "tvs", "rectifier")):
        return "D"
    return None


def infer_is_complex(description: str, mpn: str, package: str | None) -> bool:
    """Return `False` for simple passives/standard discretes, `True` for complex ICs/modules."""
    blob = f"{description} {mpn}".lower()
    words = set(re.findall(r"[a-z0-9]+", blob))
    norm_pkg = normalize_package(package)
    if norm_pkg in _PASSIVE_IMPERIAL_METRIC and _infer_passive_kind(description, mpn) in ("R", "C", "L", "LED", "D"):
        return False
    if any(
        (kw in words if len(kw) <= 3 and kw.isalnum() else kw in blob)
        for kw in _COMPLEX_KEYWORDS
    ):
        return True
    if norm_pkg in _PASSIVE_IMPERIAL_METRIC:
        return False
    return not (any(kw in blob for kw in _SIMPLE_KEYWORDS) and norm_pkg in _SIMPLE_DISCRETE_FOOTPRINTS)


def _try_get_kicad_footprints() -> list[str] | None:
    """Return indexed KiCad footprints if KiCad is available, otherwise `None`."""
    try:
        idx = get_or_build_kicad_index()
        return idx.footprints
    except Exception:  # noqa: BLE001
        return None


def resolve_footprint_for_component(
    package: str | None,
    *,
    is_complex: bool,
    description: str = "",
    mpn: str = "",
    local_footprint: str | None = None,
    kicad_footprints: list[str] | None = None,
) -> FootprintResolution:
    """Resolve a component's KiCad footprint according to simple-vs-complex rules.

    - Simple components: deduce standard KiCad footprint directly from normalized `package`.
    - Complex components: match standard KiCad footprint if available, otherwise return
      `datasheet_required` so the agent derives the footprint from datasheet dimensions.
    """
    norm_pkg = normalize_package(package)

    if local_footprint and (kicad_footprints is None or local_footprint in kicad_footprints):
        return FootprintResolution(
            status="kicad_exact",
            normalized_package=norm_pkg,
            recommended_footprint=local_footprint,
            candidates=[local_footprint],
            note="Resolved from verified/local component database definition.",
        )

    # 1. Simple components: deduce from package
    if not is_complex and norm_pkg:
        if norm_pkg in _PASSIVE_IMPERIAL_METRIC:
            metric = _PASSIVE_IMPERIAL_METRIC[norm_pkg]
            kind = _infer_passive_kind(description, mpn)
            kind_map = {
                "R": f"Resistor_SMD:R_{metric}",
                "C": f"Capacitor_SMD:C_{metric}",
                "L": f"Inductor_SMD:L_{metric}",
                "LED": f"LED_SMD:LED_{metric}",
                "D": f"Diode_SMD:D_{metric}",
            }
            if kind and kind in kind_map:
                fp = kind_map[kind]
                return FootprintResolution(
                    status="kicad_exact",
                    normalized_package=norm_pkg,
                    recommended_footprint=fp,
                    candidates=[fp],
                    note=f"Simple component footprint deduced from package '{norm_pkg}'.",
                )
            return FootprintResolution(
                status="kicad_candidates",
                normalized_package=norm_pkg,
                candidates=[kind_map["R"], kind_map["C"], kind_map["L"]],
                note=f"Ambiguous passive kind for package '{norm_pkg}'; pick matching R/C/L footprint.",
            )

        if norm_pkg in _SIMPLE_DISCRETE_FOOTPRINTS:
            fp = _SIMPLE_DISCRETE_FOOTPRINTS[norm_pkg]
            return FootprintResolution(
                status="kicad_exact",
                normalized_package=norm_pkg,
                recommended_footprint=fp,
                candidates=[fp],
                note=f"Simple discrete footprint deduced from package '{norm_pkg}'.",
            )

    # 2. Complex components (or unmapped simple packages): search KiCad footprints by package
    if norm_pkg and kicad_footprints:
        pkg_low = norm_pkg.lower()
        pkg_tokens = [tok for tok in re.split(r"[-_\s]+", pkg_low) if tok]
        # Require exact prefix token match on footprint name (after ':')
        matches: list[str] = []
        for fp in kicad_footprints:
            fp_name = fp.split(":", 1)[1].lower() if ":" in fp else fp.lower()
            if fp_name == pkg_low or fp_name.startswith((f"{pkg_low}_", f"{pkg_low}-")):
                matches.append(fp)
        if not matches and len(pkg_tokens) >= 2:
            head = f"{pkg_tokens[0]}-{pkg_tokens[1]}"
            matches = [
                fp
                for fp in kicad_footprints
                if head in (fp.split(":", 1)[1].lower() if ":" in fp else fp.lower())
            ]
        if matches:
            return FootprintResolution(
                status="kicad_candidates",
                normalized_package=norm_pkg,
                recommended_footprint=matches[0] if len(matches) == 1 else None,
                candidates=matches[:8],
                note=(
                    "Matching KiCad footprint candidates found; verify body size, pin pitch, "
                    "and thermal pad against the manufacturer datasheet."
                ),
            )

    return FootprintResolution(
        status="datasheet_required",
        normalized_package=norm_pkg,
        recommended_footprint=None,
        candidates=[],
        note=(
            "No matching KiCad footprint found; deduce pad geometry and courtyard from the "
            "manufacturer datasheet into `libs/footprints/`."
        ),
    )


def get_default_lookup_cache_path() -> Path:
    """Return the user cache file path for external component lookup responses."""
    return Path(user_cache_dir("prompt2gerber")) / "component_lookup_cache.json"


def _load_cache_entry(cache_path: Path, key: str, ttl_sec: int) -> list[dict[str, Any]] | None:
    if not cache_path.is_file():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        entry = raw.get(key)
        if not isinstance(entry, dict):
            return None
        ts = float(entry.get("ts", 0))
        if time.time() - ts > ttl_sec:
            return None
        items = entry.get("results")
        return items if isinstance(items, list) else None
    except (OSError, ValueError, TypeError):
        return None


def _save_cache_entry(cache_path: Path, key: str, results: list[ComponentLookupResult]) -> None:
    try:
        raw: dict[str, Any] = {}
        if cache_path.is_file():
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        raw[key] = {
            "ts": time.time(),
            "results": [r.model_dump(mode="json") for r in results],
        }
        # Bound cache size to latest 200 entries
        if len(raw) > 200:
            sorted_keys = sorted(raw.keys(), key=lambda k: float(raw[k].get("ts", 0)))
            for old_key in sorted_keys[:-200]:
                raw.pop(old_key, None)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(raw), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


class LocalCatalogProvider:
    """Offline provider backed by `data/components/`, GitHub cache, and workspace `libs/components/`."""

    name = "local"

    def __init__(self, workspace_dir: Path | None = None) -> None:
        self._workspace_dir = workspace_dir

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        _ = (in_stock_only, exclude_obsolete)
        matches = search_component_catalog(
            query=query,
            limit=max(limit * 2, 20),
            workspace_dir=self._workspace_dir,
        )
        full_db = load_component_db(workspace_dir=self._workspace_dir)
        by_mpn_low = {mpn.lower(): comp for mpn, comp in full_db.items()}
        norm_filter_pkg = normalize_package(package)

        out: list[ComponentLookupResult] = []
        for entry in matches:
            mpn = str(entry.get("mpn", "")).strip()
            if not mpn:
                continue
            comp = by_mpn_low.get(mpn.lower())
            pkg = comp.package if comp else entry.get("package")
            if norm_filter_pkg and normalize_package(str(pkg) if pkg else None) != norm_filter_pkg:
                continue

            raw_status = str(entry.get("status", "todo"))
            db_status: Literal["verified", "ia_extracted", "todo", "none"]
            if comp is not None:
                db_status = "verified" if comp.verification_tier != "ai_extracted" else "ia_extracted"
            elif raw_status in ("verified", "ia_extracted", "todo"):
                db_status = raw_status  # type: ignore[assignment]
            else:
                db_status = "todo"

            desc = comp.role if comp else str(entry.get("role") or entry.get("family") or "")
            is_complex = infer_is_complex(desc, mpn, str(pkg) if pkg else None)
            out.append(
                ComponentLookupResult(
                    mpn=mpn,
                    manufacturer=comp.manufacturer if comp else str(entry.get("manufacturer") or ""),
                    description=desc,
                    package=str(pkg) if pkg else None,
                    lifecycle="active",
                    is_complex=is_complex,
                    datasheet_url=comp.datasheet_url if comp else None,
                    specs=dict(comp.ratings) if comp else {},
                    offers=[],
                    local_db_status=db_status,
                    local_symbol=comp.symbol if comp else entry.get("symbol"),
                    local_footprint=comp.footprint if comp else entry.get("footprint"),
                    sources=["local"],
                )
            )
            if len(out) >= limit:
                break
        return out


def _parse_price(raw_item: dict[str, Any]) -> float | None:
    for key in ("price1", "price"):
        val = raw_item.get(key)
        if val is None or val == "":
            continue
        try:
            return float(val)
        except (ValueError, TypeError):
            pass
    price_json = raw_item.get("price_json")
    if isinstance(price_json, str):
        try:
            tiers = json.loads(price_json)
            if isinstance(tiers, list) and tiers and isinstance(tiers[0], dict):
                p = tiers[0].get("price")
                if p is not None:
                    return float(p)
        except (ValueError, TypeError):
            pass
    return None


def _parse_jlcsearch_item(raw_item: dict[str, Any]) -> ComponentLookupResult | None:
    mpn = str(raw_item.get("mfr") or raw_item.get("mpn") or "").strip()
    if not mpn:
        return None

    extra_raw = raw_item.get("extra")
    extra: dict[str, Any] = {}
    if isinstance(extra_raw, dict):
        extra = extra_raw
    elif isinstance(extra_raw, str) and extra_raw.strip().startswith("{"):
        try:
            parsed_extra = json.loads(extra_raw)
            if isinstance(parsed_extra, dict):
                extra = parsed_extra
        except ValueError:
            pass

    lcsc_raw = raw_item.get("lcsc")
    sku: str | None = None
    if lcsc_raw is not None and str(lcsc_raw).strip():
        s = str(lcsc_raw).strip().upper()
        sku = s if s.startswith("C") else f"C{s}"

    stock_val: int | None = None
    if raw_item.get("stock") is not None:
        try:
            stock_val = int(raw_item["stock"])
        except (ValueError, TypeError):
            stock_val = None

    is_basic = raw_item.get("is_basic")
    if is_basic is None:
        is_basic = raw_item.get("basic")
    if is_basic is None:
        is_basic = extra.get("basic")
    tier: str | None = None
    if is_basic is True or str(is_basic).lower() in ("1", "true", "basic"):
        tier = "Basic Part"
    elif is_basic is False or str(is_basic).lower() in ("0", "false", "extended"):
        tier = "Extended Part"

    manufacturer = str(
        raw_item.get("manufacturer")
        or extra.get("manufacturer", {}).get("name", "")
        if isinstance(extra.get("manufacturer"), dict)
        else raw_item.get("manufacturer") or extra.get("manufacturer") or ""
    ).strip()

    description = str(raw_item.get("description") or extra.get("description") or "").strip()
    package = str(raw_item.get("package") or extra.get("package") or "").strip() or None
    datasheet_url = (
        raw_item.get("datasheet")
        or raw_item.get("datasheet_url")
        or extra.get("datasheet")
        or (extra.get("datasheet", {}).get("pdf") if isinstance(extra.get("datasheet"), dict) else None)
    )
    if not isinstance(datasheet_url, str) or not datasheet_url.startswith("http"):
        datasheet_url = None

    lifecycle_raw = str(raw_item.get("lifecycle") or extra.get("lifecycle") or "").lower()
    lifecycle: Literal["active", "nrnd", "obsolete", "unknown"] = "unknown"
    if "obsolete" in lifecycle_raw or "eol" in lifecycle_raw or "discontinued" in lifecycle_raw:
        lifecycle = "obsolete"
    elif "nrnd" in lifecycle_raw or "not recommended" in lifecycle_raw:
        lifecycle = "nrnd"
    elif "active" in lifecycle_raw or (stock_val is not None and stock_val > 0):
        lifecycle = "active"

    specs: dict[str, Any] = {}
    for spec_key in ("resistance", "capacitance", "inductance", "voltage", "tolerance_fraction", "power_watts"):
        if raw_item.get(spec_key) is not None:
            specs[spec_key] = raw_item[spec_key]

    offer = SupplierOffer(
        supplier="jlcsearch",
        sku=sku,
        stock=stock_val,
        unit_price_usd=_parse_price(raw_item),
        tier=tier,
        url=f"https://www.lcsc.com/product-detail/{sku}.html" if sku else None,
    )

    return ComponentLookupResult(
        mpn=mpn,
        manufacturer=manufacturer,
        description=description,
        package=package,
        lifecycle=lifecycle,
        is_complex=infer_is_complex(description, mpn, package),
        datasheet_url=datasheet_url,
        specs=specs,
        offers=[offer],
        sources=["jlcsearch"],
    )


def _read_bounded(resp: Any, max_bytes: int, label: str) -> bytes:
    """Read an HTTP response stream in chunks while enforcing `max_bytes`."""
    content_length_raw: str | None = None
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        content_length_raw = headers.get("Content-Length")
    elif hasattr(resp, "getheader"):
        content_length_raw = resp.getheader("Content-Length")
    if content_length_raw is not None:
        try:
            if int(content_length_raw) > max_bytes:
                raise ValueError(
                    f"{label} exceeds maximum allowed size of {max_bytes} bytes."
                )
        except ValueError as exc:
            if "maximum allowed size" in str(exc):
                raise

    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk_size = min(64 * 1024, max_bytes - total_size + 1)
        chunk = resp.read(chunk_size)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise ValueError(
                f"{label} exceeds maximum allowed size of {max_bytes} bytes."
            )
        chunks.append(chunk)
    return b"".join(chunks)


class JlcSearchPublicProvider:
    """Keyless public metadata provider backed by `jlcsearch.tscircuit.com` (no EasyEDA assets)."""

    name = "jlcsearch"

    def __init__(
        self,
        base_url: str = JLCSEARCH_API_URL,
        timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_API_MAX_BYTES,
    ) -> None:
        self._base_url = base_url
        self._timeout_sec = timeout_sec
        self._max_bytes = max_bytes

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        params: dict[str, str] = {
            "q": query,
            "limit": str(max(limit * 3, 20)),
            "full": "true",
        }
        if package:
            params["package"] = package
        url = f"{self._base_url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "prompt2gerber/component-lookup",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=self._timeout_sec) as resp:
            raw_body = _read_bounded(resp, self._max_bytes, "jlcsearch API response")
            payload = json.loads(raw_body.decode("utf-8"))

        raw_items = payload.get("components", []) if isinstance(payload, dict) else []
        if not isinstance(raw_items, list):
            return []

        results: list[ComponentLookupResult] = []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            parsed = _parse_jlcsearch_item(raw_item)
            if parsed is None:
                continue
            if exclude_obsolete and parsed.lifecycle == "obsolete":
                continue
            if in_stock_only and parsed.offers:
                stock = parsed.offers[0].stock
                if stock is not None and stock <= 0:
                    continue
            results.append(parsed)
            if len(results) >= limit:
                break
        return results


def _read_workspace_fabricator_hint(workspace_dir: Path | None) -> str | None:
    if workspace_dir is None:
        return None
    constraints_path = Path(workspace_dir) / "constraints.json"
    if not constraints_path.is_file():
        return None
    try:
        raw = json.loads(constraints_path.read_text(encoding="utf-8"))
        fab = raw.get("fabricator_profile")
        return str(fab).strip().lower() if isinstance(fab, str) and fab.strip() else None
    except (OSError, ValueError, TypeError):
        return None


def _merge_component_results(
    existing: ComponentLookupResult,
    incoming: ComponentLookupResult,
) -> ComponentLookupResult:
    """Merge two provider entries sharing the same MPN."""
    merged_offers = list(existing.offers)
    seen_offers = {(o.supplier, o.sku) for o in merged_offers}
    for offer in incoming.offers:
        if (offer.supplier, offer.sku) not in seen_offers:
            merged_offers.append(offer)
            seen_offers.add((offer.supplier, offer.sku))

    merged_sources = list(existing.sources)
    for src in incoming.sources:
        if src not in merged_sources:
            merged_sources.append(src)

    db_rank = {"verified": 3, "ia_extracted": 2, "todo": 1, "none": 0}
    best_db_status = (
        existing.local_db_status
        if db_rank[existing.local_db_status] >= db_rank[incoming.local_db_status]
        else incoming.local_db_status
    )

    merged_specs = dict(incoming.specs)
    merged_specs.update(existing.specs)

    return ComponentLookupResult(
        mpn=existing.mpn,
        manufacturer=existing.manufacturer or incoming.manufacturer,
        description=existing.description or incoming.description,
        package=existing.package or incoming.package,
        lifecycle=existing.lifecycle if existing.lifecycle != "unknown" else incoming.lifecycle,
        is_complex=existing.is_complex and incoming.is_complex,
        datasheet_url=existing.datasheet_url or incoming.datasheet_url,
        specs=merged_specs,
        offers=merged_offers,
        local_db_status=best_db_status,
        local_symbol=existing.local_symbol or incoming.local_symbol,
        local_footprint=existing.local_footprint or incoming.local_footprint,
        sources=merged_sources,
    )


def lookup_components(
    query: str,
    *,
    providers: list[str] | None = None,
    package: str | None = None,
    in_stock_only: bool = True,
    exclude_obsolete: bool = True,
    limit: int = 10,
    workspace_dir: Path | None = None,
    fabricator_hint: str | None = None,
    use_cache: bool = True,
    cache_path: Path | None = None,
    cache_ttl_sec: int = DEFAULT_LOOKUP_CACHE_TTL_SEC,
    custom_providers: list[ComponentProvider] | None = None,
) -> ComponentLookupResponse:
    """Query configured providers, merge by MPN, resolve footprints, and rank results."""
    active_providers: list[ComponentProvider] = []
    provider_warnings: list[str] = []
    if custom_providers is not None:
        active_providers = list(custom_providers)
    else:
        from prompt2gerber.component_providers import build_optional_providers

        optional_registry = build_optional_providers()
        registry: dict[str, ComponentProvider] = {
            "local": LocalCatalogProvider(workspace_dir=workspace_dir),
            "jlcsearch": JlcSearchPublicProvider(),
            **optional_registry,
        }
        if providers is not None:
            seen_names: set[str] = set()
            for name in providers:
                key = name.strip().lower()
                opt_prov = optional_registry.get(key)
                if opt_prov is not None and not opt_prov.is_configured():
                    env_hint = ", ".join(opt_prov.required_env_vars)
                    provider_warnings.append(
                        f"{opt_prov.name}: skipped (set {env_hint} to enable)"
                    )
                    continue
                prov = registry.get(key)
                if prov is not None and prov.name not in seen_names:
                    active_providers.append(prov)
                    seen_names.add(prov.name)
        else:
            active_providers.extend([registry["local"], registry["jlcsearch"]])
            seen_names = {"local", "jlcsearch"}
            for opt_prov in optional_registry.values():
                if opt_prov.is_configured() and opt_prov.name not in seen_names:
                    active_providers.append(opt_prov)
                    seen_names.add(opt_prov.name)

    effective_fab_hint = (
        fabricator_hint.strip().lower()
        if fabricator_hint
        else _read_workspace_fabricator_hint(workspace_dir)
    )
    resolved_cache_path = cache_path or get_default_lookup_cache_path()

    providers_queried: list[str] = []
    merged_by_mpn: dict[str, ComponentLookupResult] = {}

    for provider in active_providers:
        providers_queried.append(provider.name)
        cache_key = hashlib.sha256(
            json.dumps(
                [provider.name, query.strip().lower(), (package or "").lower(), in_stock_only, exclude_obsolete, limit]
            ).encode("utf-8")
        ).hexdigest()

        items: list[ComponentLookupResult] | None = None
        if use_cache and provider.name != "local":
            cached_raw = _load_cache_entry(resolved_cache_path, cache_key, cache_ttl_sec)
            if cached_raw is not None:
                items = [ComponentLookupResult.model_validate(item) for item in cached_raw]

        if items is None:
            try:
                items = provider.search(
                    query,
                    limit=limit,
                    in_stock_only=in_stock_only,
                    exclude_obsolete=exclude_obsolete,
                    package=package,
                )
                if use_cache and provider.name != "local":
                    _save_cache_entry(resolved_cache_path, cache_key, items)
            except Exception as exc:  # noqa: BLE001
                provider_warnings.append(f"{provider.name}: {exc}")
                items = []

        for item in items:
            mpn_key = item.mpn.upper()
            if mpn_key in merged_by_mpn:
                merged_by_mpn[mpn_key] = _merge_component_results(merged_by_mpn[mpn_key], item)
            else:
                merged_by_mpn[mpn_key] = item

    # Enrich local DB status if an external hit happens to exist in local DB
    full_db = load_component_db(workspace_dir=workspace_dir)
    db_by_upper = {mpn.upper(): comp for mpn, comp in full_db.items()}
    kicad_footprints = _try_get_kicad_footprints()

    enriched: list[ComponentLookupResult] = []
    for mpn_key, item in merged_by_mpn.items():
        if item.local_db_status == "none" and mpn_key in db_by_upper:
            comp = db_by_upper[mpn_key]
            item = item.model_copy(
                update={
                    "local_db_status": "verified" if comp.verification_tier != "ai_extracted" else "ia_extracted",
                    "local_symbol": comp.symbol,
                    "local_footprint": comp.footprint,
                    "datasheet_url": item.datasheet_url or comp.datasheet_url,
                    "package": item.package or comp.package,
                }
            )
        fp_res = resolve_footprint_for_component(
            item.package,
            is_complex=item.is_complex,
            description=item.description,
            mpn=item.mpn,
            local_footprint=item.local_footprint,
            kicad_footprints=kicad_footprints,
        )
        enriched.append(item.model_copy(update={"footprint_resolution": fp_res}))

    q_upper = query.strip().upper()

    def _rank_key(item: ComponentLookupResult) -> tuple[int, int, int, int, int]:
        exact_mpn = 1 if item.mpn.upper() == q_upper else 0
        db_score = {"verified": 3, "ia_extracted": 2, "todo": 1, "none": 0}[item.local_db_status]
        fab_boost = 0
        if effective_fab_hint == "jlcpcb":
            for offer in item.offers:
                if offer.supplier in ("jlcsearch", "lcsc") and (offer.stock is None or offer.stock > 0):
                    fab_boost = max(fab_boost, 2 if offer.tier == "Basic Part" else 1)
        lifecycle_score = {"active": 2, "unknown": 1, "nrnd": 0, "obsolete": -1}[item.lifecycle]
        max_stock = max((o.stock or 0 for o in item.offers), default=0)
        return (exact_mpn, db_score, fab_boost, lifecycle_score, max_stock)

    enriched.sort(key=_rank_key, reverse=True)
    return ComponentLookupResponse(
        query=query,
        providers_queried=providers_queried,
        provider_warnings=provider_warnings,
        results=enriched[:limit],
    )


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _resolve_and_validate_datasheet_url(url: str) -> tuple[str, str, int, str]:
    """Validate that `url` is a public `https://` URL and return `(url, host, port, pinned_ip)`."""
    clean_url = url.strip()
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Datasheet URL must use https:// (got '{parsed.scheme or 'none'}').")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Datasheet URL is missing a hostname.")
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
        raise ValueError(f"Refusing local/internal datasheet host '{host}'.")

    port = parsed.port or 443

    # Literal IP check
    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None
    if ip_literal is not None:
        if _is_forbidden_ip(ip_literal):
            raise ValueError(f"Refusing private/local IP address '{host}'.")
        return clean_url, host, port, str(ip_literal)

    # DNS resolution check (reject if ANY resolved IP is private/loopback/reserved)
    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve datasheet host '{host}': {exc}") from exc

    pinned_ip: str | None = None
    for info in addr_infos:
        sockaddr = info[4]
        ip_str = str(sockaddr[0])
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_forbidden_ip(ip_obj):
            raise ValueError(
                f"Refusing datasheet host '{host}' resolving to private/local IP '{ip_str}'."
            )
        if pinned_ip is None:
            pinned_ip = str(ip_obj)

    if pinned_ip is None:
        raise ValueError(f"Could not resolve datasheet host '{host}' to a valid public IP.")

    return clean_url, host, port, pinned_ip


def validate_datasheet_url(url: str) -> str:
    """Validate that `url` is a public `https://` URL (SSRF-safe)."""
    return _resolve_and_validate_datasheet_url(url)[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that connects directly to a pre-validated IP while preserving Host/SNI."""

    def __init__(
        self,
        host: str,
        *,
        port: int,
        pinned_ip: str,
        timeout: int,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._ssl_context = context

    def connect(self) -> None:
        raw_sock = socket.create_connection(
            (self._pinned_ip, self.port),
            self.timeout,
        )
        try:
            self.sock = self._ssl_context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


@contextmanager
def _open_pinned_datasheet_response(
    url: str,
    *,
    timeout_sec: int,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    initial_target: tuple[str, str, int, str] | None = None,
) -> Iterator[Any]:
    """Open an HTTPS response pinned to the validated IP, re-validating every redirect hop."""
    current_url = url
    ssl_context = ssl.create_default_context()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; prompt2gerber/datasheet-fetch)"}

    for hop in range(max_redirects + 1):
        if hop == 0 and initial_target is not None:
            safe_url, host, port, pinned_ip = initial_target
        else:
            safe_url, host, port, pinned_ip = _resolve_and_validate_datasheet_url(current_url)

        parsed = urllib.parse.urlparse(safe_url)
        target_path = parsed.path or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"

        conn = _PinnedHTTPSConnection(
            host,
            port=port,
            pinned_ip=pinned_ip,
            timeout=timeout_sec,
            context=ssl_context,
        )
        try:
            conn.request("GET", target_path, headers=headers)
            resp = conn.getresponse()
        except Exception:
            conn.close()
            raise

        if resp.status in (301, 302, 303, 307, 308):
            location = resp.getheader("Location")
            conn.close()
            if not location:
                raise urllib.error.HTTPError(
                    safe_url, resp.status, resp.reason, resp.headers, None
                )
            if hop >= max_redirects:
                raise ValueError(f"Datasheet URL exceeded maximum redirects ({max_redirects}).")
            current_url = urllib.parse.urljoin(safe_url, location.strip())
            continue

        if resp.status >= 400:
            status, reason, resp_headers = resp.status, resp.reason, resp.headers
            conn.close()
            raise urllib.error.HTTPError(safe_url, status, reason, resp_headers, None)

        try:
            yield resp
        finally:
            conn.close()
        return

    raise ValueError(f"Datasheet URL exceeded maximum redirects ({max_redirects}).")


def _estimate_pdf_pages(pdf_bytes: bytes) -> int | None:
    count = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
    return count if count > 0 else None


def fetch_datasheet_secure(
    *,
    mpn: str | None = None,
    url: str | None = None,
    workspace_dir: Path | None = None,
    datasheets_dir: Path | None = None,
    max_bytes: int = DEFAULT_DATASHEET_MAX_BYTES,
    timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
) -> DatasheetFetchResult:
    """Securely download and cache a PDF datasheet (`https://`, SSRF check, `%PDF-`, size cap)."""
    resolved_url = url.strip() if url else None
    resolved_mpn = mpn.strip() if mpn else None

    if resolved_url is None and resolved_mpn:
        db = load_component_db(workspace_dir=workspace_dir)
        by_upper = {k.upper(): v for k, v in db.items()}
        comp = by_upper.get(resolved_mpn.upper())
        if comp is None:
            raise ValueError(
                f"Unknown component '{resolved_mpn}' in local DB and no datasheet URL provided."
            )
        resolved_url = comp.datasheet_url
        resolved_mpn = comp.mpn

    if not resolved_url:
        raise ValueError("Provide either `mpn` (in local DB) or `url` to fetch a datasheet.")

    initial_target = _resolve_and_validate_datasheet_url(resolved_url)
    safe_url = initial_target[0]
    dest_dir = datasheets_dir or get_cached_datasheets_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)

    stem = (
        _safe_filename(resolved_mpn)
        if resolved_mpn
        else hashlib.sha256(safe_url.encode("utf-8")).hexdigest()[:16]
    )
    pdf_path = dest_dir / f"{stem}.pdf"
    url_meta_path = dest_dir / f"{stem}.url"

    if pdf_path.is_file() and pdf_path.stat().st_size > 0:
        cached_url = (
            url_meta_path.read_text(encoding="utf-8").strip()
            if url_meta_path.is_file()
            else None
        )
        if cached_url is None or cached_url == safe_url:
            existing_bytes = pdf_path.read_bytes()
            if existing_bytes.startswith(b"%PDF-"):
                return DatasheetFetchResult(
                    mpn=resolved_mpn,
                    url=safe_url,
                    local_path=str(pdf_path),
                    size_bytes=len(existing_bytes),
                    sha256=hashlib.sha256(existing_bytes).hexdigest(),
                    cached=True,
                    valid_pdf=True,
                    page_count=_estimate_pdf_pages(existing_bytes),
                )

    with _open_pinned_datasheet_response(
        safe_url,
        timeout_sec=timeout_sec,
        initial_target=initial_target,
    ) as resp:
        data = _read_bounded(resp, max_bytes, "Datasheet")

    if not data.startswith(b"%PDF-"):
        raise ValueError("Downloaded file is not a valid PDF (missing %PDF- header).")

    tmp_path = pdf_path.with_suffix(".pdf.tmp")
    tmp_path.write_bytes(data)
    if pdf_path.exists():
        pdf_path.unlink()
    tmp_path.rename(pdf_path)
    url_meta_path.write_text(safe_url + "\n", encoding="utf-8")

    return DatasheetFetchResult(
        mpn=resolved_mpn,
        url=safe_url,
        local_path=str(pdf_path),
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        cached=False,
        valid_pdf=True,
        page_count=_estimate_pdf_pages(data),
    )
