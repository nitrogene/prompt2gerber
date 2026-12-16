"""Post-routing Specctra SES metrology analyzer (ported from OBD2 dsn_metrics.py)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class NetRoutingMetrics:
    """Per-net routed wire length and via count."""

    net_name: str
    total_length_mm: float = 0.0
    via_count: int = 0
    layers_used: set[str] = field(default_factory=set)


@dataclass
class SesMetrologyReport:
    """Summary metrology report extracted from a routed `.ses` file."""

    total_length_mm: float
    total_vias: int
    nets_routed: int
    nets: dict[str, NetRoutingMetrics]


def _ses_unit_to_mm_factor(ses_content: str) -> float:
    """Extract the coordinate-to-mm conversion factor from a Specctra `.ses` header."""
    match = re.search(r"\(resolution\s+([a-zA-Z_]+)\s+([0-9.]+)\)", ses_content)
    if not match:
        return 0.0254 / 1000.0
    unit = match.group(1).lower()
    res = float(match.group(2))
    if unit == "mil":
        return 0.0254 / res
    if unit == "um":
        return 0.001 / res
    if unit == "mm":
        return 1.0 / res
    if unit == "inch":
        return 25.4 / res
    return 0.0254 / res


def analyze_ses_file(ses_path: Path) -> SesMetrologyReport:
    """Parse a routed Specctra `.ses` file and compute per-net wire lengths and via counts."""
    content = Path(ses_path).read_text(encoding="utf-8", errors="replace")
    factor = _ses_unit_to_mm_factor(content)

    nets: dict[str, NetRoutingMetrics] = {}
    net_header_re = re.compile(r"\(net\s+([^\s()]+)")

    pos = 0
    while True:
        m = net_header_re.search(content, pos)
        if not m:
            break
        net_name = m.group(1).strip("'\"")
        start = m.start()
        depth = 0
        end = start
        for idx in range(start, len(content)):
            if content[idx] == "(":
                depth += 1
            elif content[idx] == ")":
                depth -= 1
                if depth == 0:
                    end = idx + 1
                    break
        block = content[start:end]
        pos = max(end, m.end())

        metrics = nets.setdefault(net_name, NetRoutingMetrics(net_name=net_name))
        metrics.via_count += len(re.findall(r"\(via\s+", block))

        for path_match in re.finditer(r"\(path\s+([^\s()]+)\s+[0-9.]+\s+([^)]+)\)", block):
            layer = path_match.group(1)
            metrics.layers_used.add(layer)
            coords = [float(v) * factor for v in path_match.group(2).split()]
            for i in range(0, len(coords) - 3, 2):
                metrics.total_length_mm += math.hypot(
                    coords[i + 2] - coords[i],
                    coords[i + 3] - coords[i + 1],
                )

    for m_obj in nets.values():
        m_obj.total_length_mm = round(m_obj.total_length_mm, 3)

    total_len = round(sum(n.total_length_mm for n in nets.values()), 3)
    total_vias = sum(n.via_count for n in nets.values())
    return SesMetrologyReport(
        total_length_mm=total_len,
        total_vias=total_vias,
        nets_routed=len(nets),
        nets=nets,
    )


def rip_nets_from_ses(ses_path: Path, out_path: Path, nets_to_rip: set[str]) -> int:
    """Write a copy of `ses_path` to `out_path` with `(net <name> ...)` blocks removed for `nets_to_rip`."""
    raw = Path(ses_path).read_text(encoding="utf-8", errors="replace")
    if not nets_to_rip:
        Path(out_path).write_text(raw, encoding="utf-8")
        return 0

    ripped = 0
    out_parts: list[str] = []
    n = len(raw)
    i = 0
    in_quotes = False
    net_marker = "(net "
    while i < n:
        ch = raw[i]
        if ch == '"':
            in_quotes = not in_quotes
            out_parts.append(ch)
            i += 1
            continue
        if not in_quotes and raw.startswith(net_marker, i):
            # Parse net name immediately following "(net "
            j = i + len(net_marker)
            while j < n and raw[j].isspace():
                j += 1
            if j < n and raw[j] == '"':
                j += 1
                name_start = j
                while j < n and raw[j] != '"':
                    j += 1
                net_name = raw[name_start:j]
                if j < n:
                    j += 1
            else:
                name_start = j
                while j < n and not raw[j].isspace() and raw[j] not in "()":
                    j += 1
                net_name = raw[name_start:j]

            # Find balanced end of this (net ...) S-expression
            depth = 1
            k = j
            q = False
            while k < n and depth > 0:
                c = raw[k]
                if c == '"':
                    q = not q
                elif not q:
                    if c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                k += 1

            if net_name in nets_to_rip:
                ripped += 1
                i = k
                continue

        out_parts.append(ch)
        i += 1

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text("".join(out_parts), encoding="utf-8")
    return ripped
