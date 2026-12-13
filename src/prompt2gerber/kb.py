"""Curated PCB design knowledge base loader and search utilities (`data/knowledge/`)."""

from __future__ import annotations

import importlib.resources
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any


def get_knowledge_dir() -> Path | None:
    """Locate `data/knowledge/` from the repository root or packaged wheel resources."""
    repo_candidate = Path(__file__).resolve().parents[2] / "data" / "knowledge"
    if repo_candidate.is_dir():
        return repo_candidate

    try:
        pkg_candidate = Path(str(importlib.resources.files("prompt2gerber") / "data" / "knowledge"))
        if pkg_candidate.is_dir():
            return pkg_candidate
    except (ModuleNotFoundError, TypeError):
        pass
    return None


@lru_cache(maxsize=1)
def load_design_rules() -> dict[str, dict[str, Any]]:
    """Load machine-readable rule definitions from `data/knowledge/rules/design-rules.json`."""
    kb_dir = get_knowledge_dir()
    if kb_dir is None:
        return {}
    rules_path = kb_dir / "rules" / "design-rules.json"
    if not rules_path.is_file():
        return {}
    raw = json.loads(rules_path.read_text(encoding="utf-8"))
    rules = raw.get("rules", {})
    return rules if isinstance(rules, dict) else {}


def get_rule_thresholds(
    rule_id: str,
    default: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the numeric `thresholds` dictionary for `rule_id`, or `default` if unavailable."""
    entry = load_design_rules().get(rule_id)
    if isinstance(entry, dict):
        thresholds = entry.get("thresholds")
        if isinstance(thresholds, dict):
            return thresholds
    return dict(default) if default is not None else {}


def _extract_rule_section(markdown: str, rule_id: str) -> str | None:
    """Extract the `## `<rule_id>`` or bulleted calibration section from a KB Markdown file."""
    pattern = re.compile(
        rf"^##\s+`{re.escape(rule_id)}`[^\n]*\n(.*?)(?=^##\s+`[a-z]+-\d+`|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(markdown)
    if match:
        heading_match = re.search(
            rf"^(##\s+`{re.escape(rule_id)}`[^\n]*)",
            markdown,
            re.MULTILINE,
        )
        heading = heading_match.group(1).strip() if heading_match else f"## `{rule_id}`"
        body = match.group(1).strip().rstrip("-").strip()
        return f"{heading}\n\n{body}" if body else heading

    bullet_pattern = re.compile(
        rf"^(-\s+\*\*`{re.escape(rule_id)}`[^\n]*\n(?:(?:  |\t).*\n?)*)",
        re.MULTILINE,
    )
    bullet_match = bullet_pattern.search(markdown)
    if bullet_match:
        return bullet_match.group(1).strip()
    return None


@lru_cache(maxsize=1)
def _load_sources_map() -> dict[str, dict[str, str]]:
    """Parse `data/knowledge/sources.md` into `{rule_id: {source_url, standard}}`."""
    kb_dir = get_knowledge_dir()
    if kb_dir is None:
        return {}
    sources_path = kb_dir / "sources.md"
    if not sources_path.is_file():
        return {}
    out: dict[str, dict[str, str]] = {}
    for line in sources_path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) >= 3:
            rid = parts[0].strip("` ")
            url = parts[1].strip("<> ")
            standard = parts[2]
            out[rid] = {"source_url": url, "standard": standard}
    return out


def list_kb_rules(topic: str | None = None) -> list[dict[str, Any]]:
    """Return summary metadata for all KB rules, optionally filtered by `topic`."""
    rules = load_design_rules()
    sources = _load_sources_map()
    items: list[dict[str, Any]] = []
    for rid, meta in rules.items():
        if topic and str(meta.get("topic", "")).lower() != topic.lower():
            continue
        src = sources.get(rid, {})
        items.append(
            {
                "rule_id": rid,
                "topic": meta.get("topic", ""),
                "title": meta.get("title", ""),
                "standard": meta.get("standard") or src.get("standard", ""),
                "source_url": src.get("source_url", ""),
                "doc_path": meta.get("doc_path", ""),
            }
        )
    return items


def get_kb_rule(rule_id: str) -> dict[str, Any] | None:
    """Return full metadata, thresholds, source provenance, and Markdown content for `rule_id`."""
    rules = load_design_rules()
    meta = rules.get(rule_id)
    if meta is None:
        return None
    kb_dir = get_knowledge_dir()
    sources = _load_sources_map()
    src = sources.get(rule_id, {})
    doc_path = str(meta.get("doc_path", ""))
    markdown: str | None = None
    if kb_dir is not None and doc_path:
        target = kb_dir / doc_path
        if target.is_file():
            markdown = _extract_rule_section(target.read_text(encoding="utf-8"), rule_id)
    return {
        "rule_id": rule_id,
        "topic": meta.get("topic", ""),
        "title": meta.get("title", ""),
        "standard": meta.get("standard") or src.get("standard", ""),
        "source_url": src.get("source_url", ""),
        "doc_path": doc_path,
        "thresholds": meta.get("thresholds", {}),
        "markdown": markdown or "",
    }


def search_kb(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search KB rules by keywords across rule IDs, titles, standards, and Markdown bodies."""
    tokens = [tok.lower() for tok in query.split() if tok.strip()]
    if not tokens:
        return list_kb_rules()[:limit]

    rules = load_design_rules()
    kb_dir = get_knowledge_dir()
    sources = _load_sources_map()
    doc_cache: dict[str, str] = {}
    scored: list[tuple[int, dict[str, Any]]] = []

    for rid, meta in rules.items():
        doc_path = str(meta.get("doc_path", ""))
        if kb_dir is not None and doc_path and doc_path not in doc_cache:
            target = kb_dir / doc_path
            doc_cache[doc_path] = target.read_text(encoding="utf-8") if target.is_file() else ""
        section = _extract_rule_section(doc_cache.get(doc_path, ""), rid) or ""
        header_text = f"{rid} {meta.get('topic', '')} {meta.get('title', '')} {meta.get('standard', '')}".lower()
        full_text = f"{header_text}\n{section.lower()}"
        if not all(tok in full_text for tok in tokens):
            continue
        score = sum(3 if tok in header_text else 1 for tok in tokens)
        src = sources.get(rid, {})
        scored.append(
            (
                score,
                {
                    "rule_id": rid,
                    "topic": meta.get("topic", ""),
                    "title": meta.get("title", ""),
                    "standard": meta.get("standard") or src.get("standard", ""),
                    "source_url": src.get("source_url", ""),
                    "thresholds": meta.get("thresholds", {}),
                    "excerpt": section[:400] + ("..." if len(section) > 400 else ""),
                },
            )
        )

    scored.sort(key=lambda item: (-item[0], item[1]["rule_id"]))
    return [item for _, item in scored[:limit]]
