"""Handler for 'scroll-to' command: swipe until target text or ID appears on screen."""

import time
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.cache import compute_content_hash
from llmadb.commands.input import compute_swipe_coords
from llmadb.commands.ui import detect_window_state, get_ui_snapshot
from llmadb.device import resolve_device
from llmadb.errors import (
    E_NOT_FOUND,
    E_USAGE,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_text
from llmadb.uitree import Element, Snapshot

VALID_DIRS = ("up", "down", "left", "right")
OPPOSITE_DIR = {
    "up": "down",
    "down": "up",
    "left": "right",
    "right": "left",
}
DEFAULT_MAX_SWIPES = 8
DEFAULT_DIST = 0.5
DEFAULT_DUR_MS = 300


def _parse_pos_int(raw: str, name: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be a positive integer",
            exit_code=EXIT_USAGE,
        )
    if val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be greater than 0",
            exit_code=EXIT_USAGE,
        )
    return val


def _parse_pos_float(raw: str, name: str) -> float:
    try:
        val = float(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be a valid number",
            exit_code=EXIT_USAGE,
        )
    if val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid {name} value: {raw}",
            hint=f"{name} must be greater than 0",
            exit_code=EXIT_USAGE,
        )
    return val


def match_snapshot_target(
    snapshot: Snapshot,
    text_target: Optional[str] = None,
    id_target: Optional[str] = None,
) -> Optional[Element]:
    """Return matching element if text_target or id_target is present in snapshot."""
    if id_target:
        for el in snapshot.elements:
            if (
                el.short_id == id_target
                or el.resource_id == id_target
                or el.resource_id.endswith(f"/{id_target}")
            ):
                return el
        return None

    if text_target:
        # Stage 1: Exact label match
        for el in snapshot.elements:
            if el.label == text_target:
                return el
        # Stage 2: Case-insensitive substring match
        q = text_target.lower()
        for el in snapshot.elements:
            if q in el.label.lower():
                return el
        # Stage 3: Whitespace-collapsed substring match (handles OCR/multi-line label wraps)
        compact_q = "".join(q.split())
        if len(compact_q) >= 3:
            for el in snapshot.elements:
                if compact_q in "".join(el.label.lower().split()):
                    return el
        # Stage 4: Hint attribute match
        for el in snapshot.elements:
            if el.hint and q in el.hint.lower():
                return el

    return None


def snapshot_content_signature(snapshot: Snapshot) -> Tuple[str, Tuple[Tuple[Tuple[int, int, int, int], str, str], ...]]:
    """Return (xml_hash, element_signature) for end-of-list detection."""
    xml_hash = compute_content_hash(snapshot.raw_xml) if snapshot.raw_xml else ""
    elem_sig = tuple((el.bounds, el.label, el.short_id) for el in snapshot.elements)
    return xml_hash, elem_sig


def _same_screen_content(prev: Snapshot, curr: Snapshot) -> bool:
    """Return True if two consecutive snapshots represent unchanged scrollable content."""
    # Never treat two empty/busy/animating error dumps as an end-of-list match
    if not prev.elements or not curr.elements:
        return False
    prev_hash, prev_elems = snapshot_content_signature(prev)
    curr_hash, curr_elems = snapshot_content_signature(curr)
    if prev_hash and curr_hash and prev_hash == curr_hash:
        return True
    if prev_elems and curr_elems and prev_elems == curr_elems:
        return True
    return False


def run_scroll_to(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'scroll-to' command."""
    text_target: Optional[str] = None
    id_target: Optional[str] = None
    direction = "up"
    max_swipes = DEFAULT_MAX_SWIPES
    dist = DEFAULT_DIST
    dur = DEFAULT_DUR_MS
    full_bounds = False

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
        elif a == "--dir":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dir requires argument", "specify --dir up|down|left|right", EXIT_USAGE)
            direction = args[idx + 1].lower()
            idx += 2
        elif a.startswith("--dir="):
            direction = a.split("=", 1)[1].lower()
            idx += 1
        elif a == "--max-swipes":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --max-swipes requires integer", "specify --max-swipes N", EXIT_USAGE)
            max_swipes = _parse_pos_int(args[idx + 1], "--max-swipes")
            idx += 2
        elif a.startswith("--max-swipes="):
            max_swipes = _parse_pos_int(a.split("=", 1)[1], "--max-swipes")
            idx += 1
        elif a == "--dist":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dist requires number", "specify --dist 0.5", EXIT_USAGE)
            dist = _parse_pos_float(args[idx + 1], "--dist")
            idx += 2
        elif a.startswith("--dist="):
            dist = _parse_pos_float(a.split("=", 1)[1], "--dist")
            idx += 1
        elif a == "--dur":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dur requires integer", "specify --dur 300", EXIT_USAGE)
            dur = _parse_pos_int(args[idx + 1], "--dur")
            idx += 2
        elif a.startswith("--dur="):
            dur = _parse_pos_int(a.split("=", 1)[1], "--dur")
            idx += 1
        elif a == "--bounds":
            full_bounds = True
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown scroll-to option '{a}'",
                hint="usage: llmadb scroll-to <--text X|--id Y> [--dir up|down|left|right] [--max-swipes 8] [--dist 0.5] [--dur 300] [--bounds]",
                exit_code=EXIT_USAGE,
            )

    if not text_target and not id_target:
        raise LlmadbError(
            code=E_USAGE,
            message="missing scroll-to target",
            hint="specify --text 'X' or --id 'Y'",
            exit_code=EXIT_USAGE,
        )
    if text_target and id_target:
        raise LlmadbError(
            code=E_USAGE,
            message="cannot combine --text and --id in scroll-to",
            hint="specify either --text 'X' or --id 'Y'",
            exit_code=EXIT_USAGE,
        )
    if direction not in VALID_DIRS:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid --dir value '{direction}'",
            hint="supported directions: up, down, left, right",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    target_desc = f"text '{text_target}'" if text_target else f"id '{id_target}'"
    opposite = OPPOSITE_DIR[direction]

    # Check current screen first before performing any swipe
    snap = get_ui_snapshot(adb, serial=target_serial)
    if match_snapshot_target(snap, text_target=text_target, id_target=id_target) is not None:
        emit_text(snap.format_tree(full_bounds=full_bounds), max_lines=max_lines)
        return 0

    busy_streak = 1 if (not snap.elements and b"could not get idle state" in snap.raw_xml) else 0

    for swipe_num in range(1, max_swipes + 1):
        if snap.screen_width > 0 and snap.screen_height > 0:
            width, height = snap.screen_width, snap.screen_height
        else:
            _, win_w, win_h, _ = detect_window_state(adb, serial=target_serial)
            width = win_w if win_w > 0 else 1080
            height = win_h if win_h > 0 else 1920

        x1, y1, x2, y2 = compute_swipe_coords(direction, dist, width, height)
        adb.run(
            ["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(dur)],
            serial=target_serial,
        )
        time.sleep(0.25)

        next_snap = get_ui_snapshot(adb, serial=target_serial)
        if match_snapshot_target(next_snap, text_target=text_target, id_target=id_target) is not None:
            emit_text(next_snap.format_tree(full_bounds=full_bounds), max_lines=max_lines)
            return 0

        if not next_snap.elements and b"could not get idle state" in next_snap.raw_xml:
            busy_streak += 1
            if busy_streak >= 3:
                raise LlmadbError(
                    code=E_NOT_FOUND,
                    message=f"scroll-to aborted after {swipe_num} swipe(s): screen remained busy/animating",
                    hint="uiautomator could not get idle state; use 'llmadb swipe' with 'llmadb screen --ocr'",
                    exit_code=EXIT_NOT_FOUND,
                )
        else:
            busy_streak = 0

        if _same_screen_content(snap, next_snap):
            raise LlmadbError(
                code=E_NOT_FOUND,
                message=f"scroll-to target ({target_desc}) not found; reached end of list after {swipe_num} swipe(s)",
                hint=f"try opposite direction (--dir {opposite}) or inspect current screen with 'llmadb ui'",
                exit_code=EXIT_NOT_FOUND,
            )

        snap = next_snap

    raise LlmadbError(
        code=E_NOT_FOUND,
        message=f"scroll-to target ({target_desc}) not found after {max_swipes} swipe(s)",
        hint=f"increase --max-swipes, try --dir {opposite}, or inspect current screen with 'llmadb ui'",
        exit_code=EXIT_NOT_FOUND,
    )
