"""Unit tests for `OpenAICompatibleClient` and `build_netlist_context` (`llm/client.py`)."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Self
from unittest.mock import patch

import pytest

from prompt2gerber.llm.client import OpenAICompatibleClient, build_netlist_context


class _FakeResp(io.BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def _chat_completion_bytes(content_obj: object) -> bytes:
    content = content_obj if isinstance(content_obj, str) else json.dumps(content_obj)
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")


def test_build_netlist_context_injects_selected_mpn_pinouts() -> None:
    ctx_base = build_netlist_context()
    assert "Target JSON Schema" in ctx_base
    assert "Selected Component Pinouts" not in ctx_base

    ctx_pins = build_netlist_context(selected_mpns=["RP2040", "UNKNOWN_PART"])
    assert "Selected Component Pinouts" in ctx_pins or "Available Complex Components" in ctx_pins


def test_client_requires_api_key_for_remote_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROMPT2GERBER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1")
    with pytest.raises(RuntimeError, match="No LLM API key"):
        client("sys", "usr")


def test_client_retries_transient_http_error_and_succeeds() -> None:
    client = OpenAICompatibleClient(
        api_key="test-key",
        base_url="http://127.0.0.1:11434/v1",
        max_http_retries=2,
    )
    calls = {"n": 0}

    def _fake_urlopen(_req: object, timeout: int = 90) -> _FakeResp:
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError("http://x", 429, "Too Many Requests", {}, None)  # type: ignore[arg-type]
        return _FakeResp(_chat_completion_bytes({"project": "Ok"}))

    with (
        patch("prompt2gerber.llm.client.urllib.request.urlopen", side_effect=_fake_urlopen),
        patch("prompt2gerber.llm.client.time.sleep"),
    ):
        result = client("sys", "usr")

    assert result == {"project": "Ok"}
    assert calls["n"] == 2


def test_client_does_not_retry_non_retryable_400() -> None:
    client = OpenAICompatibleClient(
        api_key="test-key",
        base_url="http://127.0.0.1:11434/v1",
        max_http_retries=2,
    )
    calls = {"n": 0}

    def _fake_urlopen(_req: object, timeout: int = 90) -> _FakeResp:
        calls["n"] += 1
        raise urllib.error.HTTPError("http://x", 400, "Bad Request", {}, None)  # type: ignore[arg-type]

    with (
        patch("prompt2gerber.llm.client.urllib.request.urlopen", side_effect=_fake_urlopen),
        pytest.raises(RuntimeError, match="LLM HTTP request failed"),
    ):
        client("sys", "usr")

    assert calls["n"] == 1


def test_client_rejects_malformed_and_non_object_json() -> None:
    client = OpenAICompatibleClient(api_key="k", base_url="http://127.0.0.1:11434/v1")

    with (
        patch(
            "prompt2gerber.llm.client.urllib.request.urlopen",
            return_value=_FakeResp(b"{}"),
        ),
        pytest.raises(ValueError, match="Malformed LLM response"),
    ):
        client("sys", "usr")

    with (
        patch(
            "prompt2gerber.llm.client.urllib.request.urlopen",
            return_value=_FakeResp(_chat_completion_bytes([1, 2, 3])),
        ),
        pytest.raises(TypeError, match="must be an object"),
    ):
        client("sys", "usr")
