"""Handler for 'wait-for' command: poll UI until target appears or disappears."""

import time
from typing import List, Optional

from llmadb.adb import Adb
from llmadb.commands.ui import get_ui_snapshot
from llmadb.device import resolve_device
from llmadb.errors import (
    E_TIMEOUT,
    E_USAGE,
    EXIT_TIMEOUT,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_text
from llmadb.uitree import Snapshot


def _parse_timeout(raw: str) -> float:
    try:
        val = float(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid --timeout value: {raw}",
            hint="timeout must be a positive number of seconds (e.g. --timeout 10)",
            exit_code=EXIT_USAGE,
        )
    if val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid --timeout value: {raw}",
            hint="timeout must be greater than 0",
            exit_code=EXIT_USAGE,
        )
    return val


def run_waitfor(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Execute wait-for command polling at 500 ms intervals."""
    text_target: Optional[str] = None
    id_target: Optional[str] = None
    gone_target: Optional[str] = None
    timeout = 10.0

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--text":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --text requires argument", "specify --text 'X'", EXIT_USAGE)
            text_target = args[idx + 1]
            idx += 2
        elif a.startswith("--text="):
            text_target = a.split("=", 1)[1]
            idx += 1
        elif a == "--id":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --id requires argument", "specify --id 'Y'", EXIT_USAGE)
            id_target = args[idx + 1]
            idx += 2
        elif a.startswith("--id="):
            id_target = a.split("=", 1)[1]
            idx += 1
        elif a == "--gone":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --gone requires argument", "specify --gone 'X'", EXIT_USAGE)
            gone_target = args[idx + 1]
            idx += 2
        elif a.startswith("--gone="):
            gone_target = a.split("=", 1)[1]
            idx += 1
        elif a == "--timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --timeout requires number", "specify timeout in seconds", EXIT_USAGE)
            timeout = _parse_timeout(args[idx + 1])
            idx += 2
        elif a.startswith("--timeout="):
            timeout = _parse_timeout(a.split("=", 1)[1])
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown wait-for option '{a}'",
                hint="usage: llmadb wait-for <--text X|--id Y|--gone X> [--timeout S]",
                exit_code=EXIT_USAGE,
            )

    if not text_target and not id_target and not gone_target:
        raise LlmadbError(
            code=E_USAGE,
            message="missing wait-for target condition",
            hint="specify --text 'X', --id 'Y', or --gone 'X'",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    start_time = time.time()
    last_snap: Optional[Snapshot] = None

    while time.time() - start_time < timeout:
        try:
            last_snap = get_ui_snapshot(adb, serial=target_serial)
        except Exception:
            last_snap = None

        if last_snap and last_snap.elements:
            if text_target:
                # Check if text target exists (label, whitespace-collapsed OCR, or hint)
                q = text_target.lower()
                compact_q = "".join(q.split())
                if any(
                    q in el.label.lower()
                    or (len(compact_q) >= 3 and compact_q in "".join(el.label.lower().split()))
                    or (el.hint and q in el.hint.lower())
                    for el in last_snap.elements
                ):
                    emit_text(last_snap.format_tree(), max_lines=max_lines)
                    return 0
            elif id_target:
                # Check if id target exists (supports Flutter Semantics(identifier:) without :id/)
                if any(
                    el.short_id == id_target
                    or el.resource_id == id_target
                    or el.resource_id.endswith(f"/{id_target}")
                    for el in last_snap.elements
                ):
                    emit_text(last_snap.format_tree(), max_lines=max_lines)
                    return 0
            elif gone_target:
                # Check if target is gone
                q = gone_target.lower()
                found = any(
                    q in el.label.lower()
                    or el.short_id == gone_target
                    or el.resource_id == gone_target
                    or el.resource_id.endswith(f"/{gone_target}")
                    for el in last_snap.elements
                )
                if not found:
                    emit_text(last_snap.format_tree(), max_lines=max_lines)
                    return 0

        time.sleep(0.5)

    condition = f"text '{text_target}'" if text_target else (f"id '{id_target}'" if id_target else f"gone '{gone_target}'")
    raise LlmadbError(
        code=E_TIMEOUT,
        message=f"wait-for condition ({condition}) timed out after {timeout}s",
        hint="verify target condition or increase --timeout",
        exit_code=EXIT_TIMEOUT,
    )
