"""Agnostic OpenAI-compatible LLM client for `netlist.json` synthesis."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Any, Protocol

from prompt2gerber.schemas import Netlist, load_component_db


class LLMCallable(Protocol):
    """Protocol for any LLM callable taking `(system_prompt, user_prompt)` -> JSON dict."""

    def __call__(self, system_prompt: str, user_prompt: str) -> dict[str, Any]: ...


def build_netlist_context(selected_mpns: Iterable[str] | None = None) -> str:
    """Build compact catalog, optional selected pinouts, and schema context for `netlist.json`."""
    db = load_component_db()
    db_lines = [
        f"- {c.mpn} ({c.manufacturer}): symbol={c.symbol or 'N/A'}, footprint={c.footprint}, "
        f"role={c.role}"
        for c in sorted(db.values(), key=lambda x: x.mpn)
    ]
    pinout_block = ""
    if selected_mpns:
        wanted = {m.strip().upper() for m in selected_mpns if m and m.strip()}
        pin_lines: list[str] = []
        for comp in sorted(db.values(), key=lambda x: x.mpn):
            if comp.mpn.upper() not in wanted or not comp.pins:
                continue
            pins_desc = ", ".join(f"{p.number}:{p.name}({p.type})" for p in comp.pins)
            pin_lines.append(f"- {comp.mpn}: {pins_desc}")
        if pin_lines:
            pinout_block = "\n\nSelected Component Pinouts (data/components):\n" + "\n".join(
                pin_lines
            )
    from prompt2gerber.schemas.block_db import load_block_db

    block_db = load_block_db()
    block_lines = [
        f"- {b.id} (min {b.min_layers}L, variants={sorted(b.variants.keys())}): "
        f"{b.description} | ports={[p.name for p in b.ports]}"
        for b in sorted(block_db.values(), key=lambda x: x.id)
    ]
    blocks_section = (
        "\n\nAvailable Pre-Routed Reference Circuit Blocks (use in `netlist.json -> blocks` whenever matching):\n"
        + "\n".join(block_lines)
        if block_lines
        else ""
    )
    schema_json = json.dumps(Netlist.model_json_schema(), indent=2)
    return (
        "Available Complex Components (data/components):\n"
        + ("\n".join(db_lines) if db_lines else "(none)")
        + pinout_block
        + blocks_section
        + "\n\nCommon KiCad Standard Parts:\n"
        "- Resistor: symbol='Device:R', footprint='Resistor_SMD:R_0603_1608Metric'\n"
        "- Capacitor: symbol='Device:C', footprint='Capacitor_SMD:C_0603_1608Metric'\n"
        "- LED: symbol='Device:LED', footprint='LED_SMD:LED_0603_1608Metric'\n"
        "\nTarget JSON Schema (`netlist.json`):\n"
        f"{schema_json}\n"
    )


class OpenAICompatibleClient:
    """Minimal HTTP client for OpenAI-compatible endpoints (OpenAI, Ollama, OpenRouter, etc.)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_sec: int = 90,
        max_http_retries: int = 2,
    ) -> None:
        self.api_key = (
            api_key
            or os.environ.get("PROMPT2GERBER_LLM_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or "ollama"
        )
        self.base_url = (
            base_url
            or os.environ.get("PROMPT2GERBER_LLM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = model or os.environ.get("PROMPT2GERBER_LLM_MODEL") or "gpt-4o-mini"
        self.timeout_sec = timeout_sec
        self.max_http_retries = max(0, max_http_retries)

    def __call__(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if (
            self.api_key == "ollama"
            and "localhost" not in self.base_url
            and "127.0.0.1" not in self.base_url
        ):
            raise RuntimeError(
                "No LLM API key configured. Set PROMPT2GERBER_LLM_API_KEY or OPENAI_API_KEY, "
                "or point PROMPT2GERBER_LLM_BASE_URL to a local Ollama/vLLM server."
            )

        payload = json.dumps(
            {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        last_exc: Exception | None = None
        raw_body = ""
        for attempt in range(self.max_http_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    raw_body = resp.read().decode("utf-8")
                last_exc = None
                break
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
                last_exc = exc
                if attempt < self.max_http_retries:
                    retryable = not isinstance(exc, urllib.error.HTTPError) or exc.code in {
                        408,
                        429,
                        500,
                        502,
                        503,
                        504,
                    }
                    if retryable:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                break
        if last_exc is not None:
            raise RuntimeError(f"LLM HTTP request failed: {last_exc}") from last_exc

        try:
            data = json.loads(raw_body)
            content = data["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Malformed LLM response payload: {exc}") from exc

        if not isinstance(parsed, dict):
            raise TypeError("LLM response JSON must be an object matching netlist.json")
        return parsed
