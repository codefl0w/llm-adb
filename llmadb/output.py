"""Shared stdout formatting helpers with optional --max-lines truncation."""

import sys
from typing import Optional, Sequence


def emit_lines(lines: Sequence[str], max_lines: Optional[int] = None) -> None:
    """Write lines to stdout, optionally truncating to max_lines."""
    if max_lines is not None and max_lines >= 0 and len(lines) > max_lines:
        truncated = len(lines) - max_lines
        for line in lines[:max_lines]:
            sys.stdout.write(line + "\n")
        sys.stdout.write(f"[truncated: {truncated} more lines]\n")
    else:
        for line in lines:
            sys.stdout.write(line + "\n")
    sys.stdout.flush()


def emit_text(text: str, max_lines: Optional[int] = None) -> None:
    """Write multi-line text to stdout, optionally truncating to max_lines."""
    if not text:
        return
    emit_lines(text.splitlines(), max_lines=max_lines)
