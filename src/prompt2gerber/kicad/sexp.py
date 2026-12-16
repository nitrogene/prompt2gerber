"""Shared S-expression parsing helpers for `.kicad_sym` and `.kicad_sch` files."""

from __future__ import annotations


def find_balanced_block(text: str, start_idx: int) -> tuple[str, int]:
    """Return the balanced S-expression starting at `start_idx` and its end index."""
    depth = 0
    in_string = False
    escaped = False
    n = len(text)
    for i in range(start_idx, n):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start_idx : i + 1], i + 1
    return text[start_idx:], n


def extract_symbol_block(text: str, symbol_name: str) -> str | None:
    """Locate the top-level `(symbol "<symbol_name>" ...)` block in a `.kicad_sym` file."""
    needle = f'(symbol "{symbol_name}"'
    pos = 0
    while True:
        idx = text.find(needle, pos)
        if idx == -1:
            return None
        after_idx = idx + len(needle)
        if after_idx < len(text) and text[after_idx] in (" ", "\t", "\r", "\n"):
            block, _ = find_balanced_block(text, idx)
            return block
        pos = after_idx
