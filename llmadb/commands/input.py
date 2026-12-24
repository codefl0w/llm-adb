"""Handlers for input primitives: type, swipe, and key."""

import sys
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.cache import load_snapshot, mark_snapshot_dirty
from llmadb.commands.clipboard import paste_text
from llmadb.commands.tap import settle_ui
from llmadb.commands.ui import detect_window_state
from llmadb.device import resolve_device
from llmadb.errors import (
    E_UNSUPPORTED,
    E_USAGE,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_text
from llmadb.uitree import Snapshot, format_snapshot_diff

KEY_MAP = {
    "home": 3,
    "back": 4,
    "enter": 66,
    "tab": 61,
    "menu": 82,
    "power": 26,
    "volup": 24,
    "voldown": 25,
    "recents": 187,
    "app_switch": 187,
    "delete": 67,
    "del": 67,
    "cut": 277,
    "copy": 278,
    "paste": 279,
}


def escape_input_text(text: str) -> str:
    """Escape text for Android input text command."""
    escaped = []
    for c in text:
        if c == " ":
            escaped.append("%s")
        elif c in r"""\"'&;()|<>*?$`~#[]{}""":
            escaped.append("\\" + c)
        else:
            escaped.append(c)
    return "".join(escaped)


def post_action_output(
    adb: Adb,
    serial: str,
    prev_snapshot: Optional[Snapshot],
    no_ui: bool,
    diff_mode: bool,
    settle_timeout: float = 2.0,
    wait_settle: bool = False,
    max_lines: Optional[int] = None,
    action_desc: str = "",
) -> int:
    """Handle standard post-action settling and output."""
    if no_ui:
        mark_snapshot_dirty(serial)
        if action_desc:
            sys.stdout.write(f"ok {action_desc}\n")
            sys.stdout.flush()
        return 0

    new_snapshot = settle_ui(
        adb,
        serial=serial,
        timeout=settle_timeout,
        wait_settle=wait_settle,
        prev_snapshot=prev_snapshot,
    )
    if diff_mode:
        output = format_snapshot_diff(prev_snapshot, new_snapshot)
    else:
        output = new_snapshot.format_tree()

    emit_text(output, max_lines=max_lines)
    return 0


def _parse_float_opt(raw: str, name: str, positive: bool = False) -> float:
    try:
        val = float(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be a valid number",
            exit_code=EXIT_USAGE,
        )
    if positive and val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be greater than 0",
            exit_code=EXIT_USAGE,
        )
    if not positive and val < 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be non-negative",
            exit_code=EXIT_USAGE,
        )
    return val


def _parse_int_opt(raw: str, name: str, positive: bool = True) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be a valid integer",
            exit_code=EXIT_USAGE,
        )
    if positive and val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be a positive integer",
            exit_code=EXIT_USAGE,
        )
    return val


def clear_focused_field(
    adb: Adb,
    serial: str,
    prev_snapshot: Optional[Snapshot] = None,
) -> None:
    """Clear text in the currently focused input field across Native, Compose, and Flutter.

    Moves cursor to end (KEYCODE_MOVE_END=123) and dispatches KEYCODE_DEL (67) in
    chunked batches (35 keys per `input keyevent` call) with a scaled timeout.
    Avoids `input keycombination 113 29` because Android's synthetic Ctrl+A modifier
    corrupts Flutter's HardwareKeyboard state and causes subsequent keyevents to drop.
    """
    max_existing_len = 0
    if prev_snapshot and prev_snapshot.elements:
        for el in prev_snapshot.elements:
            if "hint" in el.flags:
                continue
            if "focused" in el.flags or el.node_type == "input":
                if len(el.label) > max_existing_len:
                    max_existing_len = len(el.label)

    del_count = max(100, max_existing_len + 15)
    chunk_size = 35
    cmds: List[str] = ["input keyevent 123"]
    remaining = del_count
    while remaining > 0:
        batch = min(chunk_size, remaining)
        cmds.append("input keyevent " + " ".join(["67"] * batch))
        remaining -= batch

    clear_timeout = max(12.0, del_count * 0.08 + 5.0)
    adb.run(["shell", "; ".join(cmds)], serial=serial, timeout=clear_timeout)


def run_type(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'type' command."""
    text_to_type = ""
    press_enter = False
    clear_field = False
    paste_mode = False
    no_ui = False
    diff_mode = False
    wait_settle = False
    settle_timeout = 2.0
    end_of_opts = False

    idx = 0
    while idx < len(args):
        a = args[idx]
        if end_of_opts:
            if not text_to_type:
                text_to_type = a
                idx += 1
                continue
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint='usage: llmadb type "<text>" [--clear] [--enter] [--paste] [--diff] [--no-ui] [--wait-settle]',
                exit_code=EXIT_USAGE,
            )
        if a == "--":
            end_of_opts = True
            idx += 1
        elif a == "--enter":
            press_enter = True
            idx += 1
        elif a == "--clear":
            clear_field = True
            idx += 1
        elif a == "--paste":
            paste_mode = True
            idx += 1
        elif a == "--no-ui":
            no_ui = True
            idx += 1
        elif a == "--diff":
            diff_mode = True
            idx += 1
        elif a == "--wait-settle":
            wait_settle = True
            idx += 1
        elif a == "--settle-timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --settle-timeout requires number", "specify timeout in seconds", EXIT_USAGE)
            settle_timeout = _parse_float_opt(args[idx + 1], "--settle-timeout")
            idx += 2
        elif a.startswith("--settle-timeout="):
            settle_timeout = _parse_float_opt(a.split("=", 1)[1], "--settle-timeout")
            idx += 1
        elif a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown type option '{a}'",
                hint='usage: llmadb type "<text>" [--clear] [--enter] [--paste] [--diff] [--no-ui] [--wait-settle]',
                exit_code=EXIT_USAGE,
            )
        elif not text_to_type:
            text_to_type = a
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint='quote text containing spaces: llmadb type "hello world"',
                exit_code=EXIT_USAGE,
            )

    if not text_to_type and not clear_field and not press_enter:
        raise LlmadbError(
            code=E_USAGE,
            message="missing text to type",
            hint='provide text or pass --clear / --enter: llmadb type "hello"',
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    prev_snapshot = load_snapshot(target_serial)

    # Optional clear
    if clear_field:
        clear_focused_field(adb, serial=target_serial, prev_snapshot=prev_snapshot)

    if text_to_type:
        needs_paste = (
            paste_mode
            or (not text_to_type.isascii())
            or ("\n" in text_to_type)
            or ("\r" in text_to_type)
        )
        if needs_paste:
            paste_text(adb, serial=target_serial, text=text_to_type)
        else:
            escaped = escape_input_text(text_to_type)
            res = adb.run(["shell", "input", "text", escaped], serial=target_serial)
            combined = f"{res.text}\n{res.stderr_text}"
            if res.code != 0 or "Exception occurred" in combined or "NullPointerException" in combined:
                err_line = next((l.strip() for l in combined.splitlines() if l.strip()), "input text command failed")
                raise LlmadbError(
                    code=E_UNSUPPORTED,
                    message=f"input text failed: {err_line}",
                    hint="ensure an input field is focused or retry with 'llmadb type --paste'",
                    exit_code=EXIT_USAGE,
                )

    if press_enter:
        adb.run(["shell", "input", "keyevent", "66"], serial=target_serial)

    return post_action_output(
        adb=adb,
        serial=target_serial,
        prev_snapshot=prev_snapshot,
        no_ui=no_ui,
        diff_mode=diff_mode,
        settle_timeout=settle_timeout,
        wait_settle=wait_settle,
        max_lines=max_lines,
        action_desc=f'typed "{text_to_type}"',
    )


def compute_swipe_coords(
    direction: str,
    dist: float,
    width: int,
    height: int,
) -> Tuple[int, int, int, int]:
    """Compute (x1, y1, x2, y2) from direction and screen dimensions."""
    cx = width // 2
    cy = height // 2
    margin_x = int(width * 0.1)
    margin_y = int(height * 0.1)

    dx = int(width * dist)
    dy = int(height * dist)

    direction = direction.lower()
    if direction == "up":
        # Scroll down content: finger moves up
        x1 = cx
        x2 = cx
        y1 = min(height - margin_y, int(height * 0.75))
        y2 = max(margin_y, y1 - dy)
    elif direction == "down":
        # Scroll up content: finger moves down
        x1 = cx
        x2 = cx
        y1 = max(margin_y, int(height * 0.25))
        y2 = min(height - margin_y, y1 + dy)
    elif direction == "left":
        y1 = cy
        y2 = cy
        x1 = min(width - margin_x, int(width * 0.8))
        x2 = max(margin_x, x1 - dx)
    elif direction == "right":
        y1 = cy
        y2 = cy
        x1 = max(margin_x, int(width * 0.2))
        x2 = min(width - margin_x, x1 + dx)
    else:
        raise LlmadbError(
            code=E_USAGE,
            message=f"unknown swipe direction '{direction}'",
            hint="supported directions: up, down, left, right or explicit 'x1,y1 x2,y2'",
            exit_code=EXIT_USAGE,
        )

    return x1, y1, x2, y2


def _parse_xy_pair(raw: str) -> Tuple[int, int]:
    parts = raw.split(",")
    if len(parts) != 2:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid coordinates '{raw}'",
            hint="specify coordinates as x,y integers (e.g. 540,1200)",
            exit_code=EXIT_USAGE,
        )
    try:
        return int(parts[0].strip()), int(parts[1].strip())
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid coordinates '{raw}'",
            hint="specify coordinates as x,y integers (e.g. 540,1200)",
            exit_code=EXIT_USAGE,
        )


def run_swipe(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'swipe' command."""
    dist = 0.5
    dur = 300
    no_ui = False
    diff_mode = False
    wait_settle = False
    settle_timeout = 2.0

    idx = 0
    non_option_args: List[str] = []
    while idx < len(args):
        a = args[idx]
        if a == "--dist":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dist requires number", "specify swipe distance fraction (e.g. --dist 0.5)", EXIT_USAGE)
            dist = _parse_float_opt(args[idx + 1], "--dist", positive=True)
            idx += 2
        elif a.startswith("--dist="):
            dist = _parse_float_opt(a.split("=", 1)[1], "--dist", positive=True)
            idx += 1
        elif a == "--dur":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dur requires integer", "specify swipe duration in ms (e.g. --dur 300)", EXIT_USAGE)
            dur = _parse_int_opt(args[idx + 1], "--dur", positive=True)
            idx += 2
        elif a.startswith("--dur="):
            dur = _parse_int_opt(a.split("=", 1)[1], "--dur", positive=True)
            idx += 1
        elif a == "--settle-timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --settle-timeout requires number", "specify timeout in seconds", EXIT_USAGE)
            settle_timeout = _parse_float_opt(args[idx + 1], "--settle-timeout")
            idx += 2
        elif a.startswith("--settle-timeout="):
            settle_timeout = _parse_float_opt(a.split("=", 1)[1], "--settle-timeout")
            idx += 1
        elif a == "--no-ui":
            no_ui = True
            idx += 1
        elif a == "--diff":
            diff_mode = True
            idx += 1
        elif a == "--wait-settle":
            wait_settle = True
            idx += 1
        elif not a.startswith("-"):
            non_option_args.append(a)
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown swipe option '{a}'",
                hint="usage: llmadb swipe <up|down|left|right|x1,y1 x2,y2> [--dist F] [--dur MS] [--diff] [--no-ui]",
                exit_code=EXIT_USAGE,
            )

    if not non_option_args:
        raise LlmadbError(
            code=E_USAGE,
            message="missing swipe target",
            hint="usage: 'swipe up|down|left|right' or 'swipe x1,y1 x2,y2'",
            exit_code=EXIT_USAGE,
        )

    if "," in non_option_args[0]:
        if len(non_option_args) != 2 or "," not in non_option_args[1]:
            raise LlmadbError(
                code=E_USAGE,
                message=f"coordinate swipe requires start and end x,y pairs: {' '.join(non_option_args)}",
                hint="usage: llmadb swipe x1,y1 x2,y2 [--dur MS]",
                exit_code=EXIT_USAGE,
            )
        x1, y1 = _parse_xy_pair(non_option_args[0])
        x2, y2 = _parse_xy_pair(non_option_args[1])
        target_serial = resolve_device(adb, explicit_serial=serial)
        prev_snapshot = load_snapshot(target_serial)
    else:
        if len(non_option_args) > 1:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra swipe argument '{non_option_args[1]}'",
                hint="usage: 'swipe up|down|left|right' or 'swipe x1,y1 x2,y2'",
                exit_code=EXIT_USAGE,
            )
        direction = non_option_args[0]
        # Validate direction before touching device
        compute_swipe_coords(direction, dist, 1080, 1920)
        target_serial = resolve_device(adb, explicit_serial=serial)
        prev_snapshot = load_snapshot(target_serial)
        if prev_snapshot and prev_snapshot.screen_width > 0 and prev_snapshot.screen_height > 0:
            width, height = prev_snapshot.screen_width, prev_snapshot.screen_height
        else:
            _, win_w, win_h, _ = detect_window_state(adb, serial=target_serial)
            width = win_w if win_w > 0 else 1080
            height = win_h if win_h > 0 else 1920
        x1, y1, x2, y2 = compute_swipe_coords(direction, dist, width, height)

    adb.run(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(dur)], serial=target_serial)

    return post_action_output(
        adb=adb,
        serial=target_serial,
        prev_snapshot=prev_snapshot,
        no_ui=no_ui,
        diff_mode=diff_mode,
        settle_timeout=settle_timeout,
        wait_settle=wait_settle,
        max_lines=max_lines,
        action_desc=f"swiped {x1},{y1} -> {x2},{y2}",
    )


def run_key(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'key' command."""
    key_name: Optional[str] = None
    no_ui = False
    diff_mode = False
    wait_settle = False
    settle_timeout = 2.0

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--no-ui":
            no_ui = True
            idx += 1
        elif a == "--diff":
            diff_mode = True
            idx += 1
        elif a == "--wait-settle":
            wait_settle = True
            idx += 1
        elif a == "--settle-timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --settle-timeout requires number", "specify timeout in seconds", EXIT_USAGE)
            settle_timeout = _parse_float_opt(args[idx + 1], "--settle-timeout")
            idx += 2
        elif a.startswith("--settle-timeout="):
            settle_timeout = _parse_float_opt(a.split("=", 1)[1], "--settle-timeout")
            idx += 1
        elif not key_name and not a.startswith("-"):
            key_name = a
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown key option or extra argument '{a}'",
                hint=f"usage: llmadb key <{'|'.join(sorted(KEY_MAP.keys()))}|CODE> [--diff] [--no-ui]",
                exit_code=EXIT_USAGE,
            )

    if not key_name:
        raise LlmadbError(
            code=E_USAGE,
            message="missing key argument",
            hint=f"supported keys: {', '.join(sorted(KEY_MAP.keys()))} or numeric code",
            exit_code=EXIT_USAGE,
        )

    if key_name.isdigit():
        keycode = int(key_name)
    elif key_name.lower() in KEY_MAP:
        keycode = KEY_MAP[key_name.lower()]
    else:
        raise LlmadbError(
            code=E_USAGE,
            message=f"unknown key '{key_name}'",
            hint=f"supported keys: {', '.join(sorted(KEY_MAP.keys()))} or numeric keycode",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    prev_snapshot = load_snapshot(target_serial)
    adb.run(["shell", "input", "keyevent", str(keycode)], serial=target_serial)

    return post_action_output(
        adb=adb,
        serial=target_serial,
        prev_snapshot=prev_snapshot,
        no_ui=no_ui,
        diff_mode=diff_mode,
        settle_timeout=settle_timeout,
        wait_settle=wait_settle,
        max_lines=max_lines,
        action_desc=f"key {key_name} ({keycode})",
    )
