"""Append-only structured build history log (`fab/reports/build_history.jsonl`) for debugging."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prompt2gerber import __version__


def append_build_history(
    workspace_dir: Path,
    command: str,
    status: str,
    duration_sec: float,
    details: dict[str, Any] | None = None,
    error: str | None = None,
) -> Path:
    """Append a structured JSONL entry to `<workspace>/fab/reports/build_history.jsonl`."""
    reports_dir = Path(workspace_dir).resolve() / "fab" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    history_path = reports_dir / "build_history.jsonl"

    entry: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "version": __version__,
        "command": command,
        "status": status,
        "duration_sec": round(duration_sec, 3),
    }
    if details:
        entry["details"] = details
    if error is not None:
        entry["error"] = error

    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return history_path
