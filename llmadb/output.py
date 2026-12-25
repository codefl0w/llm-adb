"""Shared stdout formatting helpers with optional --max-lines truncation and EPIPE safety."""

import errno
import os
import sys
from typing import Optional, Sequence


def is_broken_pipe_error(exc: BaseException) -> bool:
    """Return True if exc represents a closed downstream stdout pipe (POSIX or Windows)."""
    if isinstance(exc, BrokenPipeError):
        return True
    if isinstance(exc, OSError):
        if exc.errno == errno.EPIPE:
            return True
        winerr = getattr(exc, "winerror", None)
        if winerr in (109, 232):  # ERROR_BROKEN_PIPE, ERROR_NO_DATA
            return True
        # Windows CRT raises OSError(EINVAL=22) when flushing stdout into a closed pipe
        if sys.platform == "win32" and exc.errno == errno.EINVAL:
            return True
    return False


def silence_broken_stdout() -> None:
    """Redirect fd 1 to devnull so Python interpreter shutdown flush does not warn on EPIPE."""
    try:
        fd = sys.stdout.fileno()
    except Exception:
        return
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, fd)
        finally:
            os.close(devnull)
    except OSError:
        pass


def emit_lines(lines: Sequence[str], max_lines: Optional[int] = None) -> None:
    """Write lines to stdout, optionally truncating to max_lines and swallowing EPIPE cleanly."""
    try:
        if max_lines is not None and max_lines >= 0 and len(lines) > max_lines:
            truncated = len(lines) - max_lines
            for line in lines[:max_lines]:
                sys.stdout.write(line + "\n")
            sys.stdout.write(f"[truncated: {truncated} more lines]\n")
        else:
            for line in lines:
                sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except OSError as exc:
        if is_broken_pipe_error(exc):
            silence_broken_stdout()
            return
        raise


def emit_text(text: str, max_lines: Optional[int] = None) -> None:
    """Write multi-line text to stdout, optionally truncating to max_lines."""
    if not text:
        return
    emit_lines(text.splitlines(), max_lines=max_lines)
