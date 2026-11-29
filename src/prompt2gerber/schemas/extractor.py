"""Datasheet PDF text extraction, LLM-assisted JSON drafting, and human approval workflow."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from prompt2gerber.schemas.component_db import (
    ComponentDefinition,
    get_builtin_components_dir,
)

DEFAULT_MAX_CHARS = 32_000


def extract_pdf_text(pdf_path: Path, max_pages: int = 25, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Extract plain text from the first `max_pages` of a datasheet PDF."""
    reader = PdfReader(str(pdf_path))
    chunks: list[str] = []
    total_len = 0

    for idx, page in enumerate(reader.pages[:max_pages], start=1):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        block = f"--- PAGE {idx} ---\n{text}\n"
        if total_len + len(block) > max_chars:
            remaining = max_chars - total_len
            if remaining > 0:
                chunks.append(block[:remaining])
            break
        chunks.append(block)
        total_len += len(block)

    return "\n".join(chunks)


def build_extraction_prompt(
    pdf_text: str,
    mpn: str,
    datasheet_url: str,
) -> str:
    """Build a structured prompt for an LLM to emit a `ComponentDefinition` JSON."""
    schema_json = json.dumps(ComponentDefinition.model_json_schema(), indent=2)
    return (
        f"Extract a `ComponentDefinition` JSON object for MPN `{mpn}` "
        f"(datasheet URL: `{datasheet_url}`).\n"
        "Set `reviewed_by_human` to `false`. Return ONLY valid JSON matching this schema:\n\n"
        f"```json\n{schema_json}\n```\n\n"
        "Datasheet excerpt:\n"
        f"{pdf_text}\n"
    )


def call_openai_compatible_extractor(
    prompt: str,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Call an OpenAI-compatible chat completions endpoint to extract component JSON."""
    resolved_key = api_key or os.environ.get("PROMPT2GERBER_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not resolved_key:
        raise RuntimeError(
            "No LLM API key found. Set PROMPT2GERBER_LLM_API_KEY or OPENAI_API_KEY, "
            "or run with --prompt-only."
        )

    resolved_base = (
        base_url
        or os.environ.get("PROMPT2GERBER_LLM_BASE_URL")
        or "https://api.openai.com/v1"
    ).rstrip("/")
    resolved_model = model or os.environ.get("PROMPT2GERBER_LLM_MODEL") or "gpt-4o-mini"

    payload = json.dumps(
        {
            "model": resolved_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": "You are an electronics hardware engineer extracting datasheet specs into strict JSON.",
                },
                {"role": "user", "content": prompt},
            ],
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{resolved_base}/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {resolved_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    content = data["choices"][0]["message"]["content"]
    return json.loads(content)


def draft_component_from_pdf(
    pdf_path: Path,
    mpn: str,
    datasheet_url: str,
    prompt_only: bool = False,
) -> tuple[ComponentDefinition | None, str]:
    """Extract text from `pdf_path` and optionally call an LLM to produce a draft.

    Returns `(draft_or_none, prompt_text)`.
    """
    pdf_text = extract_pdf_text(pdf_path)
    prompt = build_extraction_prompt(pdf_text, mpn=mpn, datasheet_url=datasheet_url)
    if prompt_only:
        return None, prompt

    raw_json = call_openai_compatible_extractor(prompt)
    raw_json["reviewed_by_human"] = False
    raw_json.setdefault("mpn", mpn)
    raw_json.setdefault("datasheet_url", datasheet_url)
    return ComponentDefinition.model_validate(raw_json), prompt


def approve_component_file(
    draft_path: Path,
    dest_dir: Path | None = None,
) -> tuple[ComponentDefinition, Path]:
    """Validate a human-reviewed draft, mark `reviewed_by_human=True`, and install it."""
    raw = json.loads(draft_path.read_text(encoding="utf-8"))
    raw["reviewed_by_human"] = True
    comp = ComponentDefinition.model_validate(raw)

    target_dir = dest_dir or get_builtin_components_dir()
    if target_dir is None:
        raise RuntimeError("Could not locate `data/components/` directory. Pass `--dest`.")

    target_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9._-]+", "-", comp.mpn.lower()).strip("-")
    out_path = target_dir / f"{slug}.json"
    out_path.write_text(
        json.dumps(comp.model_dump(mode="json", exclude_none=True), indent=2) + "\n",
        encoding="utf-8",
    )
    return comp, out_path
