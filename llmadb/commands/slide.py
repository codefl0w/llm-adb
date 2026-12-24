"""Handler for 'slide' command: drag a slider/SeekBar element to a target percentage."""

import difflib
import re
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.cache import load_snapshot
from llmadb.commands.input import post_action_output
from llmadb.commands.tap import _refresh_snapshot_for_query
from llmadb.device import resolve_device
from llmadb.errors import (
    E_AMBIGUOUS,
    E_NOT_FOUND,
    E_USAGE,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.uitree import Element, Snapshot

CURRENT_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
DEFAULT_SLIDE_DUR_MS = 300


def parse_percentage(raw: str) -> float:
    """Parse percentage string like '75%', '75', or '50.5%' into [0.0, 100.0]."""
    cleaned = raw.strip()
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()
    try:
        val = float(cleaned)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid slide percentage '{raw}'",
            hint="specify a percentage between 0 and 100 (e.g. 75% or 75)",
            exit_code=EXIT_USAGE,
        )
    if val < 0.0 or val > 100.0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"slide percentage '{raw}' out of range [0, 100]",
            hint="specify a percentage between 0 and 100 (e.g. 0%, 50%, 100%)",
            exit_code=EXIT_USAGE,
        )
    return val


def _parse_pos_int(raw: str, name: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(E_USAGE, f"invalid {name} value: {raw}", f"{name} must be a positive integer", EXIT_USAGE)
    if val <= 0:
        raise LlmadbError(E_USAGE, f"invalid {name} value: {raw}", f"{name} must be greater than 0", EXIT_USAGE)
    return val


def _parse_nonneg_float(raw: str, name: str) -> float:
    try:
        val = float(raw)
    except ValueError:
        raise LlmadbError(E_USAGE, f"invalid {name} value: {raw}", f"{name} must be a valid number", EXIT_USAGE)
    if val < 0:
        raise LlmadbError(E_USAGE, f"invalid {name} value: {raw}", f"{name} must be non-negative", EXIT_USAGE)
    return val


def _resolve_adjacent_slider(el: Element, snapshot: Snapshot) -> Element:
    """If a text/view label sits immediately above a slider element, return that slider."""
    if el.node_type == "slider":
        return el
    lx1, ly1, lx2, ly2 = el.bounds
    candidates = [
        cand for cand in snapshot.elements
        if cand.node_type == "slider"
        and cand.idx != el.idx
        and 0 <= (cand.bounds[1] - ly2) <= 160
        and cand.bounds[2] > lx1
        and cand.bounds[0] < lx2 + 400
    ]
    if candidates:
        return min(candidates, key=lambda c: c.bounds[1] - ly2)
    return el
def resolve_slide_element(
    target_arg: str,
    text_query: Optional[str],
    id_query: Optional[str],
    snapshot: Optional[Snapshot],
    expected_snap_id: Optional[int],
) -> Element:
    """Resolve slider element from latest cached snapshot by index, --id, or --text."""
    if snapshot is None:
        raise LlmadbError(
            code=E_NOT_FOUND,
            message="no UI snapshot available to resolve slider target",
            hint="run `llmadb ui` before sliding by index, id, or text",
            exit_code=EXIT_NOT_FOUND,
        )

    if expected_snap_id is not None and snapshot.id != expected_snap_id:
        raise LlmadbError(
            code=E_NOT_FOUND,
            message=f"stale snapshot: requested snap={expected_snap_id} but latest is snap={snapshot.id}",
            hint="run `llmadb ui` to refresh UI snapshot",
            exit_code=EXIT_NOT_FOUND,
        )

    if id_query:
        matches = [
            el for el in snapshot.elements
            if el.short_id == id_query or el.resource_id == id_query or el.resource_id.endswith(f"/{id_query}")
        ]
        if not matches:
            available = [el.short_id for el in snapshot.elements if el.short_id]
            hint = f"available ids: {', '.join(available[:5])}" if available else "run `llmadb ui`"
            raise LlmadbError(E_NOT_FOUND, f"no element with id '{id_query}' found", hint, EXIT_NOT_FOUND)
        if len(matches) > 1:
            sliders = [m for m in matches if m.node_type == "slider"]
            if len(sliders) == 1:
                return sliders[0]
            cands = [f"#{m.idx} @{m.center[0]},{m.center[1]}" for m in matches]
            raise LlmadbError(
                E_AMBIGUOUS,
                f"id '{id_query}' matches {len(matches)} elements: {', '.join(cands)}",
                "target specific element index (e.g. llmadb slide 5 75%)",
                EXIT_NOT_FOUND,
            )
        return matches[0]

    if text_query:
        exact = [el for el in snapshot.elements if el.label == text_query]
        if len(exact) == 1:
            return _resolve_adjacent_slider(exact[0], snapshot)
        if len(exact) > 1:
            sliders = [m for m in exact if m.node_type == "slider"]
            if len(sliders) == 1:
                return sliders[0]
            cands = [f"#{m.idx} @{m.center[0]},{m.center[1]}" for m in exact]
            raise LlmadbError(E_AMBIGUOUS, f"text '{text_query}' matches {len(exact)} elements: {', '.join(cands)}", "target specific element index", EXIT_NOT_FOUND)

        q = text_query.lower()
        sub = [el for el in snapshot.elements if q in el.label.lower()]
        if len(sub) == 1:
            return _resolve_adjacent_slider(sub[0], snapshot)
        if len(sub) > 1:
            sliders = [m for m in sub if m.node_type == "slider"]
            if len(sliders) == 1:
                return sliders[0]
            cands = [f'#{m.idx} "{m.label}"' for m in sub]
            raise LlmadbError(E_AMBIGUOUS, f"text '{text_query}' matches {len(sub)} elements: {', '.join(cands)}", "target specific element index", EXIT_NOT_FOUND)

        labels = [el.label for el in snapshot.elements if el.label]
        closest = difflib.get_close_matches(text_query, labels, n=3, cutoff=0.3)
        hint = f"closest labels: {', '.join(repr(c) for c in closest)}" if closest else "run `llmadb ui` to inspect elements"
        raise LlmadbError(E_NOT_FOUND, f"element with text '{text_query}' not found", hint, EXIT_NOT_FOUND)

    normalized = target_arg[1:] if target_arg.startswith("@") else target_arg
    if normalized and normalized.isdigit():
        target_idx = int(normalized)
        match = next((el for el in snapshot.elements if el.idx == target_idx), None)
        if not match:
            raise LlmadbError(
                E_NOT_FOUND,
                f"element index #{target_idx} not found in snap={snapshot.id}",
                "run `llmadb ui` to inspect available indices",
                EXIT_NOT_FOUND,
            )
        return match

    raise LlmadbError(
        E_USAGE,
        f"invalid slide target '{target_arg}'",
        "usage: llmadb slide <idx|--text X|--id Y> <0..100%> [--dur MS]",
        EXIT_USAGE,
    )


def compute_slide_coords(
    el: Element,
    target_pct: float,
    snapshot: Optional[Snapshot] = None,
) -> Tuple[int, int, int, int]:
    """Compute (start_x, start_y, end_x, end_y) across element track bounds for target_pct."""
    x1, y1, x2, y2 = el.bounds
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    frac = max(0.0, min(1.0, target_pct / 100.0))

    m_curr = CURRENT_PCT_RE.search(el.label or "")
    curr_frac: Optional[float] = (
        max(0.0, min(1.0, float(m_curr.group(1)) / 100.0)) if m_curr else None
    )

    # Flutter Material 3 Slider exposes SeekBar bounds covering only the square thumb (~126x126).
    # Infer the full horizontal track from its enclosing row container when thumb is square.
    if snapshot is not None and w <= int(h * 1.35) and h <= int(w * 1.35):
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        enclosing = [
            c for c in snapshot.elements
            if c.idx != el.idx
            and c.bounds[0] <= x1
            and c.bounds[2] >= x2
            and c.bounds[1] <= cy <= c.bounds[3]
            and (c.bounds[2] - c.bounds[0]) >= int(w * 2.5)
        ]
        if enclosing:
            container = min(enclosing, key=lambda c: (c.bounds[2] - c.bounds[0]) * (c.bounds[3] - c.bounds[1]))
            thumb_r = max(16, w // 2)
            right_edge = container.bounds[2] - thumb_r
            left_limit = container.bounds[0] + thumb_r
            if curr_frac is not None and curr_frac <= 0.01:
                track_start = max(left_limit, cx)
            elif curr_frac is not None and 0.05 <= curr_frac <= 0.95 and right_edge > cx:
                inferred_span = (right_edge - cx) / (1.0 - curr_frac)
                track_start = max(left_limit, int(round(right_edge - inferred_span)))
            else:
                track_start = left_limit
            track_end = max(track_start + 1, right_edge)
            tx = int(round(track_start + (track_end - track_start) * frac))
            return cx, cy, tx, cy

    start_frac = curr_frac if curr_frac is not None else 0.5

    if w >= h:
        # Horizontal slider: modest thumb inset so 0% and 100% reach full track range
        pad = min(int(h * 0.20), int(w * 0.03))
        track_start = x1 + pad
        track_end = max(track_start + 1, x2 - pad)
        span = track_end - track_start
        cy = (y1 + y2) // 2
        sx = int(round(track_start + span * start_frac))
        tx = int(round(track_start + span * frac))
        return sx, cy, tx, cy

    # Vertical slider: 0% at bottom, 100% at top
    pad = min(int(w * 0.20), int(h * 0.03))
    track_top = y1 + pad
    track_bottom = max(track_top + 1, y2 - pad)
    span = track_bottom - track_top
    cx = (x1 + x2) // 2
    sy = int(round(track_bottom - span * start_frac))
    ty = int(round(track_bottom - span * frac))
    return cx, sy, cx, ty


def run_slide(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'slide <idx|--text X|--id Y> <0..100%>' command."""
    text_query: Optional[str] = None
    id_query: Optional[str] = None
    expected_snap_id: Optional[int] = None
    dur = DEFAULT_SLIDE_DUR_MS
    no_ui = False
    diff_mode = False
    wait_settle = False
    settle_timeout = 2.0
    positionals: List[str] = []

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--text":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --text requires argument", "specify --text 'X'", EXIT_USAGE)
            text_query = args[idx + 1]
            idx += 2
        elif a.startswith("--text="):
            text_query = a.split("=", 1)[1]
            idx += 1
        elif a == "--id":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --id requires argument", "specify --id 'Y'", EXIT_USAGE)
            id_query = args[idx + 1]
            idx += 2
        elif a.startswith("--id="):
            id_query = a.split("=", 1)[1]
            idx += 1
        elif a == "--dur":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --dur requires integer", "specify duration in ms (e.g. --dur 300)", EXIT_USAGE)
            dur = _parse_pos_int(args[idx + 1], "--dur")
            idx += 2
        elif a.startswith("--dur="):
            dur = _parse_pos_int(a.split("=", 1)[1], "--dur")
            idx += 1
        elif a == "--snap":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --snap requires integer", "specify snapshot id", EXIT_USAGE)
            expected_snap_id = _parse_pos_int(args[idx + 1], "--snap")
            idx += 2
        elif a.startswith("--snap="):
            expected_snap_id = _parse_pos_int(a.split("=", 1)[1], "--snap")
            idx += 1
        elif a == "--settle-timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --settle-timeout requires number", "specify timeout in seconds", EXIT_USAGE)
            settle_timeout = _parse_nonneg_float(args[idx + 1], "--settle-timeout")
            idx += 2
        elif a.startswith("--settle-timeout="):
            settle_timeout = _parse_nonneg_float(a.split("=", 1)[1], "--settle-timeout")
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
        elif a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown slide option '{a}'",
                hint="usage: llmadb slide <idx|--text X|--id Y> <0..100%> [--dur MS] [--snap N] [--diff] [--no-ui]",
                exit_code=EXIT_USAGE,
            )
        else:
            positionals.append(a)
            idx += 1

    if text_query and id_query:
        raise LlmadbError(
            code=E_USAGE,
            message="cannot combine --text and --id in slide",
            hint="specify either --text, --id, or element index",
            exit_code=EXIT_USAGE,
        )

    if text_query or id_query:
        if len(positionals) != 1:
            raise LlmadbError(
                code=E_USAGE,
                message="slide requires a target percentage argument (e.g. 75%)",
                hint="usage: llmadb slide <--text X|--id Y> <0..100%> [--dur MS]",
                exit_code=EXIT_USAGE,
            )
        target_arg = ""
        pct_raw = positionals[0]
    else:
        if len(positionals) != 2:
            raise LlmadbError(
                code=E_USAGE,
                message="slide requires element target and percentage (e.g. llmadb slide 21 75%)",
                hint="usage: llmadb slide <idx|--text X|--id Y> <0..100%> [--dur MS]",
                exit_code=EXIT_USAGE,
            )
        target_arg, pct_raw = positionals[0], positionals[1]

    pct = parse_percentage(pct_raw)

    target_serial = resolve_device(adb, explicit_serial=serial)
    prev_snapshot = load_snapshot(target_serial)

    is_semantic_query = bool(text_query or id_query) and expected_snap_id is None
    refreshed_live = False

    if is_semantic_query and (prev_snapshot is None or prev_snapshot.dirty):
        fresh = _refresh_snapshot_for_query(adb, target_serial, prev_snapshot)
        if fresh is not None:
            prev_snapshot = fresh
        refreshed_live = True

    try:
        el = resolve_slide_element(
            target_arg=target_arg,
            text_query=text_query,
            id_query=id_query,
            snapshot=prev_snapshot,
            expected_snap_id=expected_snap_id,
        )
    except LlmadbError as err:
        if is_semantic_query and not refreshed_live and err.code == E_NOT_FOUND:
            fresh = _refresh_snapshot_for_query(adb, target_serial, prev_snapshot)
            if fresh is not None:
                prev_snapshot = fresh
                el = resolve_slide_element(
                    target_arg=target_arg,
                    text_query=text_query,
                    id_query=id_query,
                    snapshot=prev_snapshot,
                    expected_snap_id=expected_snap_id,
                )
            else:
                raise
        else:
            raise

    sx, sy, tx, ty = compute_slide_coords(el, pct, snapshot=prev_snapshot)
    if abs(tx - sx) <= 2 and abs(ty - sy) <= 2:
        adb.run(["shell", "input", "tap", str(tx), str(ty)], serial=target_serial, timeout=5.0)
    else:
        adb.run(
            ["shell", "input", "swipe", str(sx), str(sy), str(tx), str(ty), str(dur)],
            serial=target_serial,
            timeout=max(5.0, dur / 1000.0 + 5.0),
        )

    pct_label = f"{int(pct)}%" if pct == int(pct) else f"{pct:g}%"
    return post_action_output(
        adb=adb,
        serial=target_serial,
        prev_snapshot=prev_snapshot,
        no_ui=no_ui,
        diff_mode=diff_mode,
        settle_timeout=settle_timeout,
        wait_settle=wait_settle,
        max_lines=max_lines,
        action_desc=f"slid #{el.idx} to {pct_label} ({sx},{sy} -> {tx},{ty})",
    )
