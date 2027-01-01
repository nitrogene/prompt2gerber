"""Optional API-key-configured external supplier providers (v2) for `component_lookup`.

Supported providers (all graceful no-op when their environment variables are unset):
- `mouser`: `MOUSER_API_KEY`
- `digikey`: `DIGIKEY_CLIENT_ID`, `DIGIKEY_CLIENT_SECRET` (optional `DIGIKEY_SANDBOX=1`)
- `nexar` (alias `octopart`): `NEXAR_CLIENT_ID`, `NEXAR_CLIENT_SECRET`
- `lcsc`: `LCSC_API_KEY` (and optional `LCSC_API_SECRET`)
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any, Literal

from prompt2gerber.component_lookup import (
    DEFAULT_API_MAX_BYTES,
    DEFAULT_HTTP_TIMEOUT_SEC,
    ComponentLookupResult,
    SupplierOffer,
    _read_bounded,
    infer_is_complex,
)


def _normalize_lifecycle(
    raw: str | None,
    *,
    stock: int | None = None,
) -> Literal["active", "nrnd", "obsolete", "unknown"]:
    text = (raw or "").strip().lower()
    if any(tok in text for tok in ("obsolete", "eol", "discontinued", "end of life", "last time buy")):
        return "obsolete"
    if any(tok in text for tok in ("nrnd", "not recommended")):
        return "nrnd"
    if "active" in text or (stock is not None and stock > 0):
        return "active"
    return "unknown"


def _parse_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = re.sub(r"[^0-9.\-]", "", str(raw))
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, int):
        return raw
    m = re.search(r"\d+", str(raw).replace(",", ""))
    return int(m.group(0)) if m else None


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
    max_bytes: int = DEFAULT_API_MAX_BYTES,
    label: str = "Supplier API response",
) -> Any:
    body = json.dumps(payload).encode("utf-8")
    req_headers = {
        "User-Agent": "prompt2gerber/component-lookup",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = _read_bounded(resp, max_bytes, label)
    return json.loads(raw.decode("utf-8"))


def _http_post_form(
    url: str,
    form_data: dict[str, str],
    *,
    timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
    max_bytes: int = DEFAULT_API_MAX_BYTES,
    label: str = "OAuth token response",
) -> Any:
    body = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": "prompt2gerber/component-lookup",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = _read_bounded(resp, max_bytes, label)
    return json.loads(raw.decode("utf-8"))


class MouserProvider:
    """Optional Mouser Search API v1 provider configured via `MOUSER_API_KEY`."""

    name = "mouser"
    required_env_vars = ("MOUSER_API_KEY",)

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://api.mouser.com/api/v1/search/keyword",
        timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_API_MAX_BYTES,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.environ.get("MOUSER_API_KEY", "").strip()
        self._base_url = base_url
        self._timeout_sec = timeout_sec
        self._max_bytes = max_bytes

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        if not self.is_configured():
            return []
        keyword = f"{query} {package}".strip() if package else query
        url = f"{self._base_url}?{urllib.parse.urlencode({'apiKey': self._api_key})}"
        payload = {
            "SearchByKeywordRequest": {
                "keyword": keyword,
                "records": max(limit * 2, 20),
                "startingRecord": 0,
                "searchOptions": "InStock" if in_stock_only else "None",
            }
        }
        data = _http_post_json(
            url,
            payload,
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="Mouser API response",
        )
        parts = (
            data.get("SearchResults", {}).get("Parts", [])
            if isinstance(data, dict) and isinstance(data.get("SearchResults"), dict)
            else []
        )
        if not isinstance(parts, list):
            return []

        results: list[ComponentLookupResult] = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            mpn = str(part.get("ManufacturerPartNumber") or "").strip()
            if not mpn:
                continue
            stock = _parse_int(part.get("AvailabilityInStock") or part.get("Availability"))
            lifecycle = _normalize_lifecycle(str(part.get("LifecycleStatus") or ""), stock=stock)
            if exclude_obsolete and lifecycle == "obsolete":
                continue
            if in_stock_only and stock is not None and stock <= 0:
                continue

            price: float | None = None
            breaks = part.get("PriceBreaks")
            if isinstance(breaks, list) and breaks and isinstance(breaks[0], dict):
                price = _parse_float(breaks[0].get("Price"))

            ds_raw = part.get("DataSheetUrl")
            ds_url = ds_raw.strip() if isinstance(ds_raw, str) and ds_raw.strip().startswith("http") else None
            desc = str(part.get("Description") or "").strip()
            pkg = str(part.get("Package") or "").strip() or None
            sku = str(part.get("MouserPartNumber") or "").strip() or None
            detail_url = str(part.get("ProductDetailUrl") or "").strip() or None

            results.append(
                ComponentLookupResult(
                    mpn=mpn,
                    manufacturer=str(part.get("Manufacturer") or "").strip(),
                    description=desc,
                    package=pkg,
                    lifecycle=lifecycle,
                    is_complex=infer_is_complex(desc, mpn, pkg),
                    datasheet_url=ds_url,
                    offers=[
                        SupplierOffer(
                            supplier="mouser",
                            sku=sku,
                            stock=stock,
                            unit_price_usd=price,
                            url=detail_url,
                        )
                    ],
                    sources=["mouser"],
                )
            )
            if len(results) >= limit:
                break
        return results


class DigiKeyProvider:
    """Optional DigiKey Product Information v4 provider (`DIGIKEY_CLIENT_ID` + `DIGIKEY_CLIENT_SECRET`)."""

    name = "digikey"
    required_env_vars = ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET")

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        sandbox: bool | None = None,
        timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_API_MAX_BYTES,
    ) -> None:
        self._client_id = (
            client_id if client_id is not None else os.environ.get("DIGIKEY_CLIENT_ID", "").strip()
        )
        self._client_secret = (
            client_secret
            if client_secret is not None
            else os.environ.get("DIGIKEY_CLIENT_SECRET", "").strip()
        )
        use_sandbox = (
            sandbox
            if sandbox is not None
            else os.environ.get("DIGIKEY_SANDBOX", "").strip().lower() in ("1", "true", "yes")
        )
        host = "sandbox-api.digikey.com" if use_sandbox else "api.digikey.com"
        self._token_url = f"https://{host}/v1/oauth2/token"
        self._search_url = f"https://{host}/products/v4/search/keyword"
        self._timeout_sec = timeout_sec
        self._max_bytes = max_bytes

    def is_configured(self) -> bool:
        return bool(self._client_id and self._client_secret)

    def _fetch_access_token(self) -> str:
        token_data = _http_post_form(
            self._token_url,
            {
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="DigiKey OAuth token response",
        )
        token = str(token_data.get("access_token") or "").strip() if isinstance(token_data, dict) else ""
        if not token:
            raise RuntimeError("DigiKey OAuth response missing access_token.")
        return token

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        if not self.is_configured():
            return []
        token = self._fetch_access_token()
        keyword = f"{query} {package}".strip() if package else query
        payload: dict[str, Any] = {
            "Keywords": keyword,
            "Limit": max(limit * 2, 20),
            "Offset": 0,
        }
        if in_stock_only:
            payload["FilterOptionsRequest"] = {"MarketPlaceFilter": "NoFilter"}
        data = _http_post_json(
            self._search_url,
            payload,
            headers={
                "Authorization": f"Bearer {token}",
                "X-DIGIKEY-Client-Id": self._client_id,
            },
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="DigiKey API response",
        )
        products = data.get("Products", []) if isinstance(data, dict) else []
        if not isinstance(products, list):
            return []

        results: list[ComponentLookupResult] = []
        for prod in products:
            if not isinstance(prod, dict):
                continue
            mpn = str(prod.get("ManufacturerProductNumber") or "").strip()
            if not mpn:
                continue
            stock = _parse_int(prod.get("QuantityAvailable"))
            status_raw = (
                prod.get("ProductStatus", {}).get("Status")
                if isinstance(prod.get("ProductStatus"), dict)
                else prod.get("ProductStatus")
            )
            lifecycle = _normalize_lifecycle(str(status_raw or ""), stock=stock)
            if exclude_obsolete and lifecycle == "obsolete":
                continue
            if in_stock_only and stock is not None and stock <= 0:
                continue

            mfr = (
                str(prod.get("Manufacturer", {}).get("Name") or "").strip()
                if isinstance(prod.get("Manufacturer"), dict)
                else str(prod.get("Manufacturer") or "").strip()
            )
            desc_obj = prod.get("Description")
            desc = (
                str(desc_obj.get("ProductDescription") or desc_obj.get("DetailedDescription") or "").strip()
                if isinstance(desc_obj, dict)
                else str(desc_obj or "").strip()
            )
            pkg = None
            for param in prod.get("Parameters") or []:
                if isinstance(param, dict) and "package" in str(param.get("ParameterText", "")).lower():
                    pkg = str(param.get("ValueText") or "").strip() or None
                    if pkg:
                        break
            ds_raw = prod.get("DatasheetUrl")
            ds_url = ds_raw.strip() if isinstance(ds_raw, str) and ds_raw.strip().startswith("http") else None
            price = _parse_float(prod.get("UnitPrice"))
            sku = str(prod.get("DigiKeyProductNumber") or "").strip() or None
            detail_url = str(prod.get("ProductUrl") or "").strip() or None

            results.append(
                ComponentLookupResult(
                    mpn=mpn,
                    manufacturer=mfr,
                    description=desc,
                    package=pkg,
                    lifecycle=lifecycle,
                    is_complex=infer_is_complex(desc, mpn, pkg),
                    datasheet_url=ds_url,
                    offers=[
                        SupplierOffer(
                            supplier="digikey",
                            sku=sku,
                            stock=stock,
                            unit_price_usd=price,
                            url=detail_url,
                        )
                    ],
                    sources=["digikey"],
                )
            )
            if len(results) >= limit:
                break
        return results


class NexarProvider:
    """Optional Nexar/Octopart GraphQL provider (`NEXAR_CLIENT_ID` + `NEXAR_CLIENT_SECRET`)."""

    name = "nexar"
    required_env_vars = ("NEXAR_CLIENT_ID", "NEXAR_CLIENT_SECRET")

    _GRAPHQL_QUERY = """
    query SearchMpn($q: String!, $limit: Int!) {
      supSearchMpn(q: $q, limit: $limit) {
        results {
          part {
            mpn
            shortDescription
            manufacturer { name }
            bestDatasheet { url }
            specs { attribute { shortname } displayValue }
            sellers {
              company { name }
              offers {
                sku
                inventoryLevel
                clickUrl
                prices { price quantity currency }
              }
            }
          }
        }
      }
    }
    """

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        token_url: str = "https://identity.nexar.com/connect/token",
        graphql_url: str = "https://api.nexar.com/graphql",
        timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_API_MAX_BYTES,
    ) -> None:
        self._client_id = (
            client_id if client_id is not None else os.environ.get("NEXAR_CLIENT_ID", "").strip()
        )
        self._client_secret = (
            client_secret
            if client_secret is not None
            else os.environ.get("NEXAR_CLIENT_SECRET", "").strip()
        )
        self._token_url = token_url
        self._graphql_url = graphql_url
        self._timeout_sec = timeout_sec
        self._max_bytes = max_bytes

    def is_configured(self) -> bool:
        return bool(self._client_id and self._client_secret)

    def _fetch_access_token(self) -> str:
        token_data = _http_post_form(
            self._token_url,
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="Nexar OAuth token response",
        )
        token = str(token_data.get("access_token") or "").strip() if isinstance(token_data, dict) else ""
        if not token:
            raise RuntimeError("Nexar OAuth response missing access_token.")
        return token

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        if not self.is_configured():
            return []
        token = self._fetch_access_token()
        keyword = f"{query} {package}".strip() if package else query
        data = _http_post_json(
            self._graphql_url,
            {"query": self._GRAPHQL_QUERY, "variables": {"q": keyword, "limit": max(limit * 2, 20)}},
            headers={"Authorization": f"Bearer {token}"},
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="Nexar GraphQL response",
        )
        raw_results = (
            data.get("data", {}).get("supSearchMpn", {}).get("results", [])
            if isinstance(data, dict)
            else []
        )
        if not isinstance(raw_results, list):
            return []

        results: list[ComponentLookupResult] = []
        for entry in raw_results:
            part = entry.get("part") if isinstance(entry, dict) else None
            if not isinstance(part, dict):
                continue
            mpn = str(part.get("mpn") or "").strip()
            if not mpn:
                continue
            mfr = (
                str(part.get("manufacturer", {}).get("name") or "").strip()
                if isinstance(part.get("manufacturer"), dict)
                else ""
            )
            desc = str(part.get("shortDescription") or "").strip()
            ds_obj = part.get("bestDatasheet")
            ds_raw = ds_obj.get("url") if isinstance(ds_obj, dict) else None
            ds_url = ds_raw.strip() if isinstance(ds_raw, str) and ds_raw.strip().startswith("http") else None

            pkg: str | None = None
            lifecycle_raw = ""
            for spec in part.get("specs") or []:
                if not isinstance(spec, dict):
                    continue
                sname = str((spec.get("attribute") or {}).get("shortname") or "").lower()
                sval = str(spec.get("displayValue") or "").strip()
                if "case_package" in sname or sname == "package":
                    pkg = sval or pkg
                elif "lifecycle" in sname:
                    lifecycle_raw = sval

            offers: list[SupplierOffer] = []
            max_stock = 0
            for seller in part.get("sellers") or []:
                if not isinstance(seller, dict):
                    continue
                seller_name = str((seller.get("company") or {}).get("name") or "nexar").strip().lower()
                for off in seller.get("offers") or []:
                    if not isinstance(off, dict):
                        continue
                    stock = _parse_int(off.get("inventoryLevel"))
                    if stock is not None:
                        max_stock = max(max_stock, stock)
                    price: float | None = None
                    prices = off.get("prices")
                    if isinstance(prices, list) and prices and isinstance(prices[0], dict):
                        price = _parse_float(prices[0].get("price"))
                    offers.append(
                        SupplierOffer(
                            supplier=seller_name,
                            sku=str(off.get("sku") or "").strip() or None,
                            stock=stock,
                            unit_price_usd=price,
                            url=str(off.get("clickUrl") or "").strip() or None,
                        )
                    )

            lifecycle = _normalize_lifecycle(lifecycle_raw, stock=max_stock if offers else None)
            if exclude_obsolete and lifecycle == "obsolete":
                continue
            if in_stock_only and offers and max_stock <= 0:
                continue

            results.append(
                ComponentLookupResult(
                    mpn=mpn,
                    manufacturer=mfr,
                    description=desc,
                    package=pkg,
                    lifecycle=lifecycle,
                    is_complex=infer_is_complex(desc, mpn, pkg),
                    datasheet_url=ds_url,
                    offers=offers[:5],
                    sources=["nexar"],
                )
            )
            if len(results) >= limit:
                break
        return results


class LcscOfficialProvider:
    """Optional official LCSC API provider configured via `LCSC_API_KEY`."""

    name = "lcsc"
    required_env_vars = ("LCSC_API_KEY",)

    def __init__(
        self,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str = "https://api.lcsc.com/rest/wmsc2agent/search/product",
        timeout_sec: int = DEFAULT_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_API_MAX_BYTES,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.environ.get("LCSC_API_KEY", "").strip()
        self._api_secret = (
            api_secret if api_secret is not None else os.environ.get("LCSC_API_SECRET", "").strip()
        )
        self._base_url = base_url
        self._timeout_sec = timeout_sec
        self._max_bytes = max_bytes

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        in_stock_only: bool = True,
        exclude_obsolete: bool = True,
        package: str | None = None,
    ) -> list[ComponentLookupResult]:
        if not self.is_configured():
            return []
        keyword = f"{query} {package}".strip() if package else query
        headers = {"X-API-KEY": self._api_key}
        if self._api_secret:
            headers["X-API-SECRET"] = self._api_secret
        data = _http_post_json(
            self._base_url,
            {"keyword": keyword, "pageSize": max(limit * 2, 20), "currentPage": 1},
            headers=headers,
            timeout_sec=self._timeout_sec,
            max_bytes=self._max_bytes,
            label="LCSC API response",
        )
        raw_items = (
            data.get("result", {}).get("productList", [])
            if isinstance(data, dict) and isinstance(data.get("result"), dict)
            else []
        )
        if not isinstance(raw_items, list):
            return []

        results: list[ComponentLookupResult] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            mpn = str(item.get("productModel") or item.get("mpn") or "").strip()
            if not mpn:
                continue
            stock = _parse_int(item.get("stockNumber"))
            lifecycle = _normalize_lifecycle(str(item.get("lifecycle") or ""), stock=stock)
            if exclude_obsolete and lifecycle == "obsolete":
                continue
            if in_stock_only and stock is not None and stock <= 0:
                continue

            price: float | None = None
            price_list = item.get("productPriceList")
            if isinstance(price_list, list) and price_list and isinstance(price_list[0], dict):
                price = _parse_float(price_list[0].get("productPrice"))

            sku_raw = str(item.get("productCode") or "").strip().upper()
            sku = sku_raw if sku_raw else None
            ds_raw = item.get("pdfUrl")
            ds_url = ds_raw.strip() if isinstance(ds_raw, str) and ds_raw.strip().startswith("http") else None
            desc = str(item.get("productIntroEn") or item.get("description") or "").strip()
            pkg = str(item.get("encapStandard") or "").strip() or None

            results.append(
                ComponentLookupResult(
                    mpn=mpn,
                    manufacturer=str(item.get("brandNameEn") or "").strip(),
                    description=desc,
                    package=pkg,
                    lifecycle=lifecycle,
                    is_complex=infer_is_complex(desc, mpn, pkg),
                    datasheet_url=ds_url,
                    offers=[
                        SupplierOffer(
                            supplier="lcsc",
                            sku=sku,
                            stock=stock,
                            unit_price_usd=price,
                            url=f"https://www.lcsc.com/product-detail/{sku}.html" if sku else None,
                        )
                    ],
                    sources=["lcsc"],
                )
            )
            if len(results) >= limit:
                break
        return results


def build_optional_providers() -> dict[str, MouserProvider | DigiKeyProvider | NexarProvider | LcscOfficialProvider]:
    """Instantiate all optional API-key-configured providers (graceful no-op when unconfigured)."""
    nexar = NexarProvider()
    return {
        "mouser": MouserProvider(),
        "digikey": DigiKeyProvider(),
        "nexar": nexar,
        "octopart": nexar,
        "lcsc": LcscOfficialProvider(),
    }
