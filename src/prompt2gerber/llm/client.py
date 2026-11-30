"""Agnostic OpenAI-compatible LLM client for `netlist.json` synthesis."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Protocol

from prompt2gerber.schemas import Netlist, load_component_db


class LLMCallable(Protocol):
    """Protocol for any LLM callable taking `(system_prompt, user_prompt)` -> JSON dict."""

    def __call__(self, system_prompt: str, user_prompt: str) -> dict[str, Any]: ...


def build_netlist_context() -> str:
    """Build compact catalog and schema context for `netlist.json` generation."""
    db = load_component_db()
    db_lines = [
        f"- {c.mpn} ({c.manufacturer}): symbol={c.symbol or 'N/A'}, footprint={c.footprint}, "
        f"role={c.role}"
        for c in sorted(db.values(), key=lambda x: x.mpn)
    ]
    schema_json = json.dumps(Netlist.model_json_schema(), indent=2)
    return (
        "Available Complex Components (data/components):\n"
        + ("\n".join(db_lines) if db_lines else "(none)")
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
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        content = data["choices"][0]["message"]["content"]
        return json.loads(content)
