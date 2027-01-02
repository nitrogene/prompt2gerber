"""Unit and integration tests for provider-agnostic component lookup, datasheet fetch, and libs/components/."""

from __future__ import annotations

import json
import socket
from io import BytesIO
from pathlib import Path
from typing import Self
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from prompt2gerber.cli import app
from prompt2gerber.component_lookup import (
    ComponentLookupResult,
    JlcSearchPublicProvider,
    SupplierOffer,
    fetch_datasheet_secure,
    lookup_components,
    normalize_package,
    resolve_footprint_for_component,
    validate_datasheet_url,
)
from prompt2gerber.mcp_server import handle_mcp_request
from prompt2gerber.migration_audit import audit_workspace_migration
from prompt2gerber.schemas.component_db import load_component_db, search_component_catalog

runner = CliRunner()


class _FakeHttpResp(BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_workspace_libs_components_override(tmp_path: Path) -> None:
    """`load_component_db` and `search_component_catalog` load project-local `libs/components/`."""
    local_dir = tmp_path / "libs" / "components"
    local_dir.mkdir(parents=True)
    (local_dir / "custom-ic.json").write_text(
        json.dumps(
            {
                "mpn": "ACME-9000QFN",
                "manufacturer": "AcmeSemi",
                "family": "power",
                "role": "Custom buck controller",
                "package": "QFN-24",
                "footprint": "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm",
                "symbol": "Custom:ACME9000",
                "datasheet_url": "https://example.com/acme9000.pdf",
                "verification_tier": "human_verified",
            }
        ),
        encoding="utf-8",
    )

    db = load_component_db(workspace_dir=tmp_path)
    assert "ACME-9000QFN" in db
    assert db["ACME-9000QFN"].verification_tier == "human_verified"

    matches = search_component_catalog("ACME-9000", workspace_dir=tmp_path)
    assert len(matches) == 1
    assert matches[0]["mpn"] == "ACME-9000QFN"
    assert matches[0]["status"] == "verified"
    assert matches[0]["source"] == "workspace"


def test_load_component_db_ignores_stale_user_cache(tmp_path: Path) -> None:
    """A stale user-cache JSON with 0 pins must not silently downgrade a richer builtin definition."""
    fake_cache = tmp_path / "cache"
    fake_cache.mkdir()
    (fake_cache / "tps54331dr.json").write_text(
        json.dumps(
            {
                "mpn": "TPS54331DR",
                "manufacturer": "Texas Instruments",
                "role": "stale cache stub",
                "package": "SOIC-8",
                "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "datasheet_url": "https://www.ti.com/lit/ds/symlink/tps54331.pdf",
                "verification_tier": "ai_extracted",
                "pins": [],
            }
        ),
        encoding="utf-8-sig",
    )

    with (
        patch("prompt2gerber.schemas.component_db.get_cached_components_dir", return_value=fake_cache),
        pytest.warns(UserWarning, match="Ignoring stale cached component"),
    ):
        db = load_component_db(workspace_dir=tmp_path)

    assert len(db["TPS54331DR"].pins) == 8
    assert db["TPS54331DR"].verification_tier == "human_verified"


def test_normalize_package_and_footprint_resolution() -> None:
    """Simple components deduce footprints from package; complex ICs match KiCad or require datasheet."""
    assert normalize_package("0603 (1608 Metric)") == "0603"
    assert normalize_package("8-SOIC") == "SOIC-8"
    assert normalize_package("SO8") == "SOIC-8"
    assert normalize_package("SOT23-5") == "SOT-23-5"

    # Simple resistor -> kicad_exact
    res_r = resolve_footprint_for_component(
        "0603 (1608 Metric)",
        is_complex=False,
        description="10k Ohm 1% Chip Resistor",
        mpn="RC0603FR-0710KL",
    )
    assert res_r.status == "kicad_exact"
    assert res_r.recommended_footprint == "Resistor_SMD:R_0603_1608Metric"

    # Simple capacitor -> kicad_exact
    res_c = resolve_footprint_for_component(
        "0402",
        is_complex=False,
        description="100nF 16V X7R MLCC Capacitor",
        mpn="CL05B104KO5NNNC",
    )
    assert res_c.status == "kicad_exact"
    assert res_c.recommended_footprint == "Capacitor_SMD:C_0402_1005Metric"

    # Simple discrete SOT-23 -> kicad_exact
    res_q = resolve_footprint_for_component(
        "SOT-23",
        is_complex=False,
        description="N-Channel MOSFET",
        mpn="2N7002",
    )
    assert res_q.status == "kicad_exact"
    assert res_q.recommended_footprint == "Package_TO_SOT_SMD:SOT-23"

    # Complex IC with matching KiCad footprints -> kicad_candidates
    res_ic = resolve_footprint_for_component(
        "8-SOIC",
        is_complex=True,
        description="3A Buck Converter",
        mpn="TPS54331DR",
        kicad_footprints=[
            "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
            "Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm",
        ],
    )
    assert res_ic.status == "kicad_candidates"
    assert "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm" in res_ic.candidates

    # Complex IC with custom/unmatched package -> datasheet_required
    res_custom = resolve_footprint_for_component(
        "WLCSP-42-CUSTOM",
        is_complex=True,
        description="Custom RF Transceiver",
        mpn="RFX-42",
        kicad_footprints=["Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"],
    )
    assert res_custom.status == "datasheet_required"
    assert res_custom.recommended_footprint is None


def test_jlcsearch_provider_parsing_and_filtering() -> None:
    """`JlcSearchPublicProvider` normalizes offers and filters out-of-stock/obsolete items."""
    payload = {
        "components": [
            {
                "lcsc": 10982,
                "mfr": "TPS54331DR",
                "package": "SOIC-8",
                "description": "3A Step-Down Buck Converter",
                "stock": 5400,
                "price1": 0.48,
                "is_basic": False,
                "extra": json.dumps(
                    {
                        "manufacturer": {"name": "Texas Instruments"},
                        "datasheet": "https://www.ti.com/lit/ds/symlink/tps54331.pdf",
                    }
                ),
            },
            {
                "lcsc": 99999,
                "mfr": "ZERO-STOCK-IC",
                "package": "SOIC-8",
                "description": "Out of stock IC",
                "stock": 0,
                "price1": 1.0,
            },
            {
                "lcsc": 88888,
                "mfr": "OLD-OBSOLETE-IC",
                "package": "SOIC-8",
                "description": "Obsolete IC",
                "stock": 50,
                "lifecycle": "Obsolete",
            },
        ]
    }
    provider = JlcSearchPublicProvider()
    with patch(
        "prompt2gerber.component_lookup.urllib.request.urlopen",
        return_value=_FakeHttpResp(json.dumps(payload).encode("utf-8")),
    ):
        results = provider.search("TPS54331", in_stock_only=True, exclude_obsolete=True)

    assert len(results) == 1
    item = results[0]
    assert item.mpn == "TPS54331DR"
    assert item.manufacturer == "Texas Instruments"
    assert item.datasheet_url == "https://www.ti.com/lit/ds/symlink/tps54331.pdf"
    assert item.offers[0].supplier == "jlcsearch"
    assert item.offers[0].sku == "C10982"
    assert item.offers[0].tier == "Extended Part"


def test_lookup_merges_caches_degrades_and_ranks_with_fab_hint(tmp_path: Path) -> None:
    """`lookup_components` merges providers, uses TTL cache, degrades gracefully, and applies soft fab hint."""
    calls = {"ext": 0}

    class _MockExtProvider:
        name = "mock_ext"

        def search(
            self,
            query: str,
            *,
            limit: int = 10,
            in_stock_only: bool = True,
            exclude_obsolete: bool = True,
            package: str | None = None,
        ) -> list[ComponentLookupResult]:
            _ = (query, limit, in_stock_only, exclude_obsolete, package)
            calls["ext"] += 1
            return [
                ComponentLookupResult(
                    mpn="PART-ALPHA",
                    manufacturer="AlphaSemi",
                    description="Voltage Regulator",
                    package="SOT-23-5",
                    lifecycle="active",
                    offers=[SupplierOffer(supplier="other", sku="A1", stock=10000)],
                    sources=["mock_ext"],
                ),
                ComponentLookupResult(
                    mpn="PART-BETA",
                    manufacturer="BetaSemi",
                    description="Voltage Regulator",
                    package="SOT-23-5",
                    lifecycle="active",
                    offers=[
                        SupplierOffer(
                            supplier="jlcsearch",
                            sku="C12345",
                            stock=500,
                            tier="Basic Part",
                        )
                    ],
                    sources=["mock_ext"],
                ),
            ]

    class _FailingProvider:
        name = "broken_provider"

        def search(self, query: str, **kwargs: object) -> list[ComponentLookupResult]:
            _ = (query, kwargs)
            raise TimeoutError("simulated timeout")

    cache_file = tmp_path / "lookup_cache.json"
    with patch("prompt2gerber.component_lookup._try_get_kicad_footprints", return_value=[]):
        # Without fab hint: higher stock PART-ALPHA ranks first
        res1 = lookup_components(
            "regulator",
            custom_providers=[_MockExtProvider(), _FailingProvider()],
            cache_path=cache_file,
            use_cache=True,
        )
        assert len(res1.provider_warnings) == 1
        assert "broken_provider" in res1.provider_warnings[0]
        assert [r.mpn for r in res1.results] == ["PART-ALPHA", "PART-BETA"]
        assert calls["ext"] == 1

        # Second call hits cache (no second call to _MockExtProvider) and applies soft jlcpcb hint
        res2 = lookup_components(
            "regulator",
            custom_providers=[_MockExtProvider()],
            fabricator_hint="jlcpcb",
            cache_path=cache_file,
            use_cache=True,
        )
        assert calls["ext"] == 1
        assert [r.mpn for r in res2.results] == ["PART-BETA", "PART-ALPHA"]


def test_fetch_datasheet_secure_ssrf_pdf_size_and_cache(tmp_path: Path) -> None:
    """`fetch_datasheet_secure` enforces https, anti-SSRF, `%PDF-`, size cap, and caching."""
    # Reject non-HTTPS
    with pytest.raises(ValueError, match="https://"):
        validate_datasheet_url("http://example.com/ds.pdf")

    # Reject localhost / private IP literals
    with pytest.raises(ValueError, match="local/internal"):
        validate_datasheet_url("https://localhost/ds.pdf")
    with pytest.raises(ValueError, match="private/local"):
        validate_datasheet_url("https://127.0.0.1/ds.pdf")
    with pytest.raises(ValueError, match="private/local"):
        validate_datasheet_url("https://192.168.1.10/ds.pdf")

    # Reject hostname resolving to private IP
    with (
        patch(
            "prompt2gerber.component_lookup.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))],
        ),
        pytest.raises(ValueError, match="private/local"),
    ):
        validate_datasheet_url("https://internal.example.com/ds.pdf")

    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    # Reject non-PDF payload
    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            return_value=_FakeHttpResp(b"<html>not a pdf</html>"),
        ),
        pytest.raises(ValueError, match="not a valid PDF"),
    ):
        fetch_datasheet_secure(
            mpn="BAD-PDF",
            url="https://example.com/bad.pdf",
            datasheets_dir=tmp_path,
        )

    # Reject oversized PDF
    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            return_value=_FakeHttpResp(b"%PDF-1.7 " + b"0" * 2048),
        ),
        pytest.raises(ValueError, match="maximum allowed size"),
    ):
        fetch_datasheet_secure(
            mpn="HUGE-PDF",
            url="https://example.com/huge.pdf",
            datasheets_dir=tmp_path,
            max_bytes=512,
        )

    # Valid PDF downloaded once, then served from cache
    sample_pdf = b"%PDF-1.7\n1 0 obj << /Type /Page >> endobj\n2 0 obj << /Type /Page >> endobj\n%%EOF"
    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            return_value=_FakeHttpResp(sample_pdf),
        ) as mock_open,
    ):
        first = fetch_datasheet_secure(
            mpn="DEMO-PDF-1",
            url="https://example.com/demo.pdf",
            datasheets_dir=tmp_path,
        )
        second = fetch_datasheet_secure(
            mpn="DEMO-PDF-1",
            url="https://example.com/demo.pdf",
            datasheets_dir=tmp_path,
        )

    assert first.cached is False
    assert first.valid_pdf is True
    assert first.page_count == 2
    assert second.cached is True
    assert second.local_path == first.local_path
    assert mock_open.call_count == 1


def test_mcp_and_cli_component_lookup_and_fetch(tmp_path: Path) -> None:
    """MCP tools and CLI commands execute `component_lookup` and `component_fetch_datasheet` cleanly."""
    with patch("prompt2gerber.component_lookup._try_get_kicad_footprints", return_value=[]):
        mcp_res = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {
                    "name": "component_lookup",
                    "arguments": {"query": "TPS54331", "providers": ["local"]},
                },
            }
        )
    assert mcp_res is not None and mcp_res["result"]["isError"] is False
    payload = json.loads(mcp_res["result"]["content"][0]["text"])
    assert any(item["mpn"] == "TPS54331DR" for item in payload["results"])

    cli_res = runner.invoke(
        app, ["components", "lookup", "TPS54331", "--provider", "local", "--json"]
    )
    assert cli_res.exit_code == 0
    cli_payload = json.loads(cli_res.stdout)
    assert any(item["mpn"] == "TPS54331DR" for item in cli_payload["results"])

    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch(
            "prompt2gerber.component_lookup.get_cached_datasheets_dir",
            return_value=tmp_path,
        ),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            return_value=_FakeHttpResp(b"%PDF-1.4\n/Type /Page\n%%EOF"),
        ),
    ):
        mcp_ds = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {
                    "name": "component_fetch_datasheet",
                    "arguments": {"mpn": "TPS54331DR"},
                },
            }
        )
    assert mcp_ds is not None and mcp_ds["result"]["isError"] is False
    ds_payload = json.loads(mcp_ds["result"]["content"][0]["text"])
    assert ds_payload["valid_pdf"] is True
    assert ds_payload["mpn"] == "TPS54331DR"


def test_migration_audit_flags_obsolete_component(tmp_path: Path) -> None:
    """`audit_workspace_migration` warns when a component in `netlist.json` is obsolete/NRND."""
    (tmp_path / "netlist.json").write_text(
        json.dumps(
            {
                "components": {
                    "U1": {
                        "mpn": "OLD-REG-1",
                        "symbol": "Regulator_Linear:AMS1117-3.3",
                        "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
                        "block": "power",
                        "role": "regulator",
                        "lifecycle": "obsolete",
                    }
                },
                "power_rails": {},
                "nets": [],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "constraints.json").write_text(
        json.dumps({"fabricator_profile": "jlcpcb", "board": {"width_mm": 50, "height_mm": 40, "layers": 2}}),
        encoding="utf-8",
    )
    items = audit_workspace_migration(tmp_path)
    assert any(item.code == "obsolete_or_nrnd_component" and item.severity == "warn" for item in items)


def test_fetch_datasheet_pins_resolved_ip_and_blocks_ssrf_redirects(tmp_path: Path) -> None:
    """M1: datasheet fetch dials the validated IP directly (no DNS rebinding) and validates redirects."""
    from unittest.mock import MagicMock

    from prompt2gerber.component_lookup import _PinnedHTTPSConnection

    # 1. Verify _PinnedHTTPSConnection dials pinned_ip directly and preserves SNI server_hostname
    fake_ctx = MagicMock()
    fake_raw_sock = MagicMock()
    conn = _PinnedHTTPSConnection(
        "datasheets.example.com",
        port=443,
        pinned_ip="93.184.216.34",
        timeout=5,
        context=fake_ctx,
    )
    with patch(
        "prompt2gerber.component_lookup.socket.create_connection",
        return_value=fake_raw_sock,
    ) as mock_create_conn:
        conn.connect()
    mock_create_conn.assert_called_once_with(("93.184.216.34", 443), 5)
    fake_ctx.wrap_socket.assert_called_once_with(
        fake_raw_sock, server_hostname="datasheets.example.com"
    )

    # 2. Verify fetch_datasheet_secure resolves DNS only once and passes pinned_ip to connection
    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    sample_pdf = b"%PDF-1.7\n/Type /Page\n%%EOF"
    seen_targets: list[tuple[str, int, str]] = []

    class _FakePinnedConn:
        def __init__(
            self,
            host: str,
            *,
            port: int,
            pinned_ip: str,
            timeout: int,
            context: object,
        ) -> None:
            _ = (timeout, context)
            seen_targets.append((host, port, pinned_ip))
            self._host = host

        def request(self, method: str, target: str, headers: dict[str, str] | None = None) -> None:
            _ = (method, target, headers)

        def getresponse(self) -> object:
            resp = _FakeHttpResp(sample_pdf)
            resp.status = 200  # type: ignore[attr-defined]
            resp.reason = "OK"  # type: ignore[attr-defined]
            resp.headers = {}  # type: ignore[attr-defined]
            resp.getheader = lambda _k, default=None: default  # type: ignore[attr-defined]
            return resp

        def close(self) -> None:
            pass

    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns) as mock_dns,
        patch("prompt2gerber.component_lookup._PinnedHTTPSConnection", _FakePinnedConn),
    ):
        res = fetch_datasheet_secure(
            mpn="PINNED-1",
            url="https://datasheets.example.com/part.pdf",
            datasheets_dir=tmp_path,
        )
    assert res.valid_pdf is True
    assert mock_dns.call_count == 1
    assert seen_targets == [("datasheets.example.com", 443, "93.184.216.34")]

    # 3. Verify redirect to private IP is rejected
    class _RedirectToPrivateConn(_FakePinnedConn):
        def getresponse(self) -> object:
            resp = _FakeHttpResp(b"")
            resp.status = 302  # type: ignore[attr-defined]
            resp.reason = "Found"  # type: ignore[attr-defined]
            resp.headers = {"Location": "https://127.0.0.1/internal.pdf"}  # type: ignore[attr-defined]
            resp.getheader = lambda k, default=None: resp.headers.get(k, default)  # type: ignore[attr-defined]
            return resp

    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch("prompt2gerber.component_lookup._PinnedHTTPSConnection", _RedirectToPrivateConn),
        pytest.raises(ValueError, match="private/local"),
    ):
        fetch_datasheet_secure(
            mpn="REDIR-SSRF",
            url="https://datasheets.example.com/redirect.pdf",
            datasheets_dir=tmp_path,
        )


def test_jlcsearch_provider_caps_response_size() -> None:
    """M2: `JlcSearchPublicProvider.search()` rejects responses exceeding `max_bytes`."""
    provider = JlcSearchPublicProvider(max_bytes=64)
    oversized_body = json.dumps({"components": [{"mfr": "X" * 200}]}).encode("utf-8")

    # Streaming body exceeding max_bytes
    with (
        patch(
            "prompt2gerber.component_lookup.urllib.request.urlopen",
            return_value=_FakeHttpResp(oversized_body),
        ),
        pytest.raises(ValueError, match="maximum allowed size"),
    ):
        provider.search("TEST")

    # Oversized Content-Length header fails fast
    resp_with_cl = _FakeHttpResp(b"{}")
    resp_with_cl.headers = {"Content-Length": "999999"}  # type: ignore[attr-defined]
    with (
        patch(
            "prompt2gerber.component_lookup.urllib.request.urlopen",
            return_value=resp_with_cl,
        ),
        pytest.raises(ValueError, match="maximum allowed size"),
    ):
        provider.search("TEST")


def test_fetch_datasheet_refreshes_cache_when_url_changes(tmp_path: Path) -> None:
    """`fetch_datasheet_secure` invalidates MPN cache when a different URL is requested."""
    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    pdf_v1 = b"%PDF-1.7\n%v1\n/Type /Page\n%%EOF"
    pdf_v2 = b"%PDF-1.7\n%v2\n/Type /Page\n/Type /Page\n%%EOF"

    with (
        patch("prompt2gerber.component_lookup.socket.getaddrinfo", return_value=public_dns),
        patch(
            "prompt2gerber.component_lookup._open_pinned_datasheet_response",
            side_effect=[_FakeHttpResp(pdf_v1), _FakeHttpResp(pdf_v2)],
        ) as mock_open,
    ):
        r1 = fetch_datasheet_secure(
            mpn="URL-SWAP-IC",
            url="https://example.com/v1.pdf",
            datasheets_dir=tmp_path,
        )
        # Same MPN + same URL -> cache hit
        r1_cached = fetch_datasheet_secure(
            mpn="URL-SWAP-IC",
            url="https://example.com/v1.pdf",
            datasheets_dir=tmp_path,
        )
        # Same MPN + new URL -> re-downloads v2
        r2 = fetch_datasheet_secure(
            mpn="URL-SWAP-IC",
            url="https://example.com/v2.pdf",
            datasheets_dir=tmp_path,
        )

    assert r1.cached is False
    assert r1_cached.cached is True
    assert r2.cached is False
    assert r2.page_count == 2
    assert Path(r2.local_path).read_bytes() == pdf_v2
    assert mock_open.call_count == 2


def test_optional_v2_providers_graceful_noop_and_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Optional v2 providers no-op when unconfigured and normalize mocked API payloads cleanly."""
    from prompt2gerber.component_providers import (
        DigiKeyProvider,
        LcscOfficialProvider,
        MouserProvider,
        NexarProvider,
    )

    for env_key in (
        "MOUSER_API_KEY",
        "DIGIKEY_CLIENT_ID",
        "DIGIKEY_CLIENT_SECRET",
        "NEXAR_CLIENT_ID",
        "NEXAR_CLIENT_SECRET",
        "LCSC_API_KEY",
        "LCSC_API_SECRET",
    ):
        monkeypatch.delenv(env_key, raising=False)

    for prov in (MouserProvider(), DigiKeyProvider(), NexarProvider(), LcscOfficialProvider()):
        assert prov.is_configured() is False
        assert prov.search("TPS54331") == []

    # Explicit unconfigured provider emits a warning and skips cleanly
    with patch("prompt2gerber.component_lookup._try_get_kicad_footprints", return_value=[]):
        skipped_res = lookup_components(
            "TPS54331",
            providers=["mouser"],
            cache_path=tmp_path / "cache.json",
            use_cache=False,
        )
    assert skipped_res.results == []
    assert any("MOUSER_API_KEY" in w for w in skipped_res.provider_warnings)

    # 1. Mouser configured
    mouser_payload = {
        "SearchResults": {
            "Parts": [
                {
                    "ManufacturerPartNumber": "TPS54331DR",
                    "Manufacturer": "Texas Instruments",
                    "Description": "3A Buck Regulator",
                    "Package": "SOIC-8",
                    "LifecycleStatus": "Active",
                    "AvailabilityInStock": "1200",
                    "PriceBreaks": [{"Price": "$0.95"}],
                    "DataSheetUrl": "https://www.ti.com/lit/ds/symlink/tps54331.pdf",
                    "MouserPartNumber": "595-TPS54331DR",
                    "ProductDetailUrl": "https://www.mouser.com/ProductDetail/595-TPS54331DR",
                }
            ]
        }
    }
    with patch(
        "prompt2gerber.component_providers.urllib.request.urlopen",
        return_value=_FakeHttpResp(json.dumps(mouser_payload).encode("utf-8")),
    ):
        m_res = MouserProvider(api_key="test-key").search("TPS54331")
    assert len(m_res) == 1
    assert m_res[0].mpn == "TPS54331DR"
    assert m_res[0].offers[0].supplier == "mouser"
    assert m_res[0].offers[0].stock == 1200
    assert m_res[0].offers[0].unit_price_usd == 0.95

    # 2. DigiKey configured (OAuth token + search)
    dk_token = {"access_token": "dk-tok-123"}
    dk_payload = {
        "Products": [
            {
                "ManufacturerProductNumber": "STM32F405RGT6",
                "Manufacturer": {"Name": "STMicroelectronics"},
                "Description": {"ProductDescription": "ARM Cortex-M4 MCU"},
                "ProductStatus": {"Status": "Active"},
                "QuantityAvailable": 850,
                "UnitPrice": 6.42,
                "DatasheetUrl": "https://www.st.com/resource/en/datasheet/stm32f405rg.pdf",
                "DigiKeyProductNumber": "497-11767-ND",
                "Parameters": [{"ParameterText": "Package / Case", "ValueText": "64-LQFP"}],
            }
        ]
    }
    with patch(
        "prompt2gerber.component_providers.urllib.request.urlopen",
        side_effect=[
            _FakeHttpResp(json.dumps(dk_token).encode("utf-8")),
            _FakeHttpResp(json.dumps(dk_payload).encode("utf-8")),
        ],
    ):
        dk_res = DigiKeyProvider(client_id="id", client_secret="sec", sandbox=True).search("STM32F405")
    assert len(dk_res) == 1
    assert dk_res[0].mpn == "STM32F405RGT6"
    assert dk_res[0].package == "64-LQFP"
    assert dk_res[0].offers[0].supplier == "digikey"

    # 3. Nexar configured (OAuth token + GraphQL)
    nx_token = {"access_token": "nx-tok-123"}
    nx_payload = {
        "data": {
            "supSearchMpn": {
                "results": [
                    {
                        "part": {
                            "mpn": "SN65HVD230DR",
                            "shortDescription": "3.3V CAN Transceiver",
                            "manufacturer": {"name": "Texas Instruments"},
                            "bestDatasheet": {"url": "https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf"},
                            "specs": [{"attribute": {"shortname": "case_package"}, "displayValue": "SOIC-8"}],
                            "sellers": [
                                {
                                    "company": {"name": "Mouser"},
                                    "offers": [
                                        {
                                            "sku": "595-SN65HVD230DR",
                                            "inventoryLevel": 4000,
                                            "prices": [{"price": 1.15}],
                                        }
                                    ],
                                }
                            ],
                        }
                    }
                ]
            }
        }
    }
    with patch(
        "prompt2gerber.component_providers.urllib.request.urlopen",
        side_effect=[
            _FakeHttpResp(json.dumps(nx_token).encode("utf-8")),
            _FakeHttpResp(json.dumps(nx_payload).encode("utf-8")),
        ],
    ):
        nx_res = NexarProvider(client_id="id", client_secret="sec").search("SN65HVD230")
    assert len(nx_res) == 1
    assert nx_res[0].mpn == "SN65HVD230DR"
    assert nx_res[0].offers[0].stock == 4000

    # 4. LCSC official configured
    lcsc_payload = {
        "result": {
            "productList": [
                {
                    "productModel": "AMS1117-3.3",
                    "brandNameEn": "AMS",
                    "productIntroEn": "1A 3.3V LDO Regulator",
                    "encapStandard": "SOT-223",
                    "stockNumber": 50000,
                    "productPriceList": [{"productPrice": "0.06"}],
                    "pdfUrl": "https://datasheet.lcsc.com/ams1117.pdf",
                    "productCode": "C6186",
                }
            ]
        }
    }
    with patch(
        "prompt2gerber.component_providers.urllib.request.urlopen",
        return_value=_FakeHttpResp(json.dumps(lcsc_payload).encode("utf-8")),
    ):
        lcsc_res = LcscOfficialProvider(api_key="key").search("AMS1117-3.3")
    assert len(lcsc_res) == 1
    assert lcsc_res[0].offers[0].sku == "C6186"
    assert lcsc_res[0].offers[0].unit_price_usd == 0.06



