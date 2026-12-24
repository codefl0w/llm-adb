"""Handler for 'tap' command with target resolution and post-action UI settling."""

import difflib
import sys
import time
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.cache import (
    compute_content_hash,
    get_next_snapshot_id,
    load_snapshot,
    mark_snapshot_dirty,
    save_snapshot,
)
from llmadb.commands.ui import (
    detect_active_toasts,
    dump_hierarchy_bytes,
    enrich_snapshot_with_window_state,
    get_ui_snapshot,
)
from llmadb.device import resolve_device
from llmadb.errors import (
    E_AMBIGUOUS,
    E_NOT_FOUND,
    E_SECURE_OR_EMPTY,
    E_USAGE,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_text
from llmadb.uitree import Element, Snapshot, format_snapshot_diff, parse_ui_tree


def settle_ui(
    adb: Adb,
    serial: str,
    timeout: float = 2.0,
    interval: float = 0.25,
    wait_settle: bool = False,
    prev_snapshot: Optional[Snapshot] = None,
) -> Snapshot:
    """Wait for UI to settle. Fast by default (150ms animation pause + single dump)."""
    time.sleep(0.15)
    # Probe ephemeral LENGTH_SHORT (~2s) toasts before uiautomator dump blocks for 1-3.5s
    early_toasts = detect_active_toasts(adb, serial=serial)
    raw_bytes = dump_hierarchy_bytes(adb, serial=serial)

    if wait_settle and b"could not get idle state" not in raw_bytes:
        start_time = time.time()
        last_hash = compute_content_hash(raw_bytes)
        while time.time() - start_time < timeout:
            time.sleep(interval)
            next_bytes = dump_hierarchy_bytes(adb, serial=serial)
            current_hash = compute_content_hash(next_bytes)
            raw_bytes = next_bytes
            if current_hash == last_hash or b"could not get idle state" in next_bytes:
                break
            last_hash = current_hash

    snap_id = get_next_snapshot_id(serial)
    snapshot = parse_ui_tree(raw_bytes, snapshot_id=snap_id)
    enrich_snapshot_with_window_state(adb, serial=serial, snapshot=snapshot, raw_bytes=raw_bytes)
    for tw in early_toasts:
        if tw not in snapshot.warnings:
            snapshot.warnings.append(tw)

    # Preserve prior OCR elements if screen remained busy/animating on the same app and orientation
    if (
        not snapshot.elements
        and b"could not get idle state" in raw_bytes
        and prev_snapshot is not None
    ):
        prev_ocr = [el for el in prev_snapshot.elements if el.node_type == "ocr"]
        same_app = (
            not prev_snapshot.app_package
            or not snapshot.app_package
            or prev_snapshot.app_package == snapshot.app_package
        )
        same_orient = prev_snapshot.rotation == snapshot.rotation
        if prev_ocr and same_app and same_orient:
            snapshot.elements = list(prev_ocr)
            snapshot.warnings.append(
                f"! retained {len(prev_ocr)} OCR elements from snap={prev_snapshot.id} "
                f"(re-run 'llmadb screen --ocr' if layout changed)"
            )

    save_snapshot(serial, snapshot)
    return snapshot


def _safe_element_tap_point(el: Element, snapshot: Snapshot) -> Tuple[int, int]:
    """Return tap (x, y) for element, clamping away from bottom gesture navigation inset."""
    cx, cy = el.center
    screen_h = snapshot.screen_height
    if screen_h > 0:
        gesture_cutoff = screen_h - 66
        y1 = el.bounds[1]
        if cy >= gesture_cutoff and y1 < gesture_cutoff:
            safe_y = min(gesture_cutoff - 4, (y1 + gesture_cutoff) // 2)
            cy = max(y1 + 2, safe_y)
    return cx, cy


def resolve_tap_target(
    target_arg: str,
    text_query: Optional[str],
    id_query: Optional[str],
    snapshot: Optional[Snapshot],
    expected_snap_id: Optional[int],
) -> Tuple[int, int, str]:
    """Resolve target to (x, y, description)."""
    # Case 1: Explicit coordinates "x,y"
    if target_arg and "," in target_arg:
        parts = target_arg.split(",", 1)
        try:
            x, y = int(parts[0].strip()), int(parts[1].strip())
            desc = f"coords @{x},{y}"
            if snapshot and snapshot.elements:
                containing = [
                    el for el in snapshot.elements
                    if el.bounds[0] <= x <= el.bounds[2] and el.bounds[1] <= y <= el.bounds[3]
                ]
                if containing:
                    best = min(
                        containing,
                        key=lambda e: (e.bounds[2] - e.bounds[0]) * (e.bounds[3] - e.bounds[1]),
                    )
                    desc = f'coords @{x},{y} (hits #{best.idx} [{best.node_type}] "{best.label}")'
            return x, y, desc
        except ValueError:
            pass

    if snapshot is None:
        raise LlmadbError(
            code=E_NOT_FOUND,
            message="no UI snapshot available to resolve target",
            hint="run `llmadb ui` before tapping by index, id, or text",
            exit_code=EXIT_NOT_FOUND,
        )

    if expected_snap_id is not None and snapshot.id != expected_snap_id:
        raise LlmadbError(
            code=E_NOT_FOUND,
            message=f"stale snapshot: requested snap={expected_snap_id} but latest is snap={snapshot.id}",
            hint="run `llmadb ui` to refresh UI snapshot",
            exit_code=EXIT_NOT_FOUND,
        )

    # Case 2: Target by index (numeric string or @idx)
    normalized_idx_arg = target_arg[1:] if target_arg.startswith("@") else target_arg
    if normalized_idx_arg and normalized_idx_arg.isdigit():
        target_idx = int(normalized_idx_arg)
        match = next((el for el in snapshot.elements if el.idx == target_idx), None)
        if not match:
            if not snapshot.elements and any("busy/animating" in w for w in snapshot.warnings):
                hint = "screen was busy/animating; run `llmadb screen --ocr` to extract tappable elements"
            else:
                hint = "run `llmadb ui` to inspect available indices"
            raise LlmadbError(
                code=E_NOT_FOUND,
                message=f"element index #{target_idx} not found in snap={snapshot.id}",
                hint=hint,
                exit_code=EXIT_NOT_FOUND,
            )
        tx, ty = _safe_element_tap_point(match, snapshot)
        return tx, ty, f"#{match.idx} [{match.node_type}] \"{match.label}\""

    # Case 3: Target by --id
    if id_query:
        matches = [
            el for el in snapshot.elements
            if el.short_id == id_query or el.resource_id.endswith(f"/{id_query}") or el.resource_id == id_query
        ]
        if not matches:
            available_ids = [el.short_id for el in snapshot.elements if el.short_id]
            if available_ids:
                hint = f"available ids: {', '.join(available_ids[:5])}"
            elif not snapshot.elements and any("busy/animating" in w for w in snapshot.warnings):
                hint = "screen was busy/animating; run `llmadb screen --ocr` to extract tappable elements"
            else:
                hint = "run `llmadb ui`"
            raise LlmadbError(
                code=E_NOT_FOUND,
                message=f"no element with id '{id_query}' found",
                hint=hint,
                exit_code=EXIT_NOT_FOUND,
            )
        if len(matches) > 1:
            candidates = [f"#{m.idx} @{m.center[0]},{m.center[1]}" for m in matches]
            raise LlmadbError(
                code=E_AMBIGUOUS,
                message=f"id '{id_query}' matches {len(matches)} elements: {', '.join(candidates)}",
                hint="target specific element index (e.g. tap 3)",
                exit_code=EXIT_NOT_FOUND,
            )
        m = matches[0]
        tx, ty = _safe_element_tap_point(m, snapshot)
        return tx, ty, f"id={id_query} (#{m.idx})"

    # Case 4: Target by --text
    if text_query:
        # Stage 1: Exact match first
        exact_matches = [el for el in snapshot.elements if el.label == text_query]
        if len(exact_matches) == 1:
            m = exact_matches[0]
            tx, ty = _safe_element_tap_point(m, snapshot)
            return tx, ty, f"#{m.idx} \"{m.label}\""
        if len(exact_matches) > 1:
            candidates = [f"#{m.idx} @{m.center[0]},{m.center[1]}" for m in exact_matches]
            raise LlmadbError(
                code=E_AMBIGUOUS,
                message=f"text '{text_query}' matches {len(exact_matches)} elements: {', '.join(candidates)}",
                hint="target specific element index (e.g. tap 2)",
                exit_code=EXIT_NOT_FOUND,
            )

        # Stage 2: Case-insensitive substring match
        query_lower = text_query.lower()
        sub_matches = [el for el in snapshot.elements if query_lower in el.label.lower()]
        if len(sub_matches) == 1:
            m = sub_matches[0]
            tx, ty = _safe_element_tap_point(m, snapshot)
            return tx, ty, f"#{m.idx} \"{m.label}\""
        if len(sub_matches) > 1:
            candidates = [f"#{m.idx} \"{m.label}\"" for m in sub_matches]
            raise LlmadbError(
                code=E_AMBIGUOUS,
                message=f"text query '{text_query}' matches {len(sub_matches)} elements: {', '.join(candidates)}",
                hint="target specific element index (e.g. tap 4)",
                exit_code=EXIT_NOT_FOUND,
            )

        # Stage 3: Whitespace-collapsed substring match (handles OCR space drops like "CLAIMREWARD")
        compact_query = "".join(query_lower.split())
        if len(compact_query) >= 3:
            compact_matches = [
                el for el in snapshot.elements
                if compact_query in "".join(el.label.lower().split())
            ]
            if len(compact_matches) == 1:
                m = compact_matches[0]
                tx, ty = _safe_element_tap_point(m, snapshot)
                return tx, ty, f"#{m.idx} \"{m.label}\""
            if len(compact_matches) > 1:
                candidates = [f"#{m.idx} \"{m.label}\"" for m in compact_matches]
                raise LlmadbError(
                    code=E_AMBIGUOUS,
                    message=f"text query '{text_query}' matches {len(compact_matches)} elements: {', '.join(candidates)}",
                    hint="target specific element index (e.g. tap 4)",
                    exit_code=EXIT_NOT_FOUND,
                )

        # Stage 4: Match against element hint attribute (e.g. prefilled Flutter TextField labelText/hintText)
        hint_matches = [el for el in snapshot.elements if el.hint and query_lower in el.hint.lower()]
        if len(hint_matches) == 1:
            m = hint_matches[0]
            tx, ty = _safe_element_tap_point(m, snapshot)
            return tx, ty, f"#{m.idx} \"{m.hint}\""
        if len(hint_matches) > 1:
            candidates = [f"#{m.idx} \"{m.hint}\"" for m in hint_matches]
            raise LlmadbError(
                code=E_AMBIGUOUS,
                message=f"text query '{text_query}' matches {len(hint_matches)} hint fields: {', '.join(candidates)}",
                hint="target specific element index (e.g. tap 4)",
                exit_code=EXIT_NOT_FOUND,
            )

        # No match found, find closest or warn if busy screen produced empty snapshot
        labels = [el.label for el in snapshot.elements if el.label]
        closest = difflib.get_close_matches(text_query, labels, n=3, cutoff=0.3)
        if closest:
            hint = f"closest labels: {', '.join(repr(c) for c in closest)}"
        elif not snapshot.elements and any("busy/animating" in w for w in snapshot.warnings):
            hint = "screen was busy/animating; run `llmadb screen --ocr` to extract tappable text"
        else:
            hint = "run `llmadb ui` to inspect labels"
        raise LlmadbError(
            code=E_NOT_FOUND,
            message=f"element with text '{text_query}' not found",
            hint=hint,
            exit_code=EXIT_NOT_FOUND,
        )

    raise LlmadbError(
        code=E_USAGE,
        message="missing tap target",
        hint="provide index ('tap 5'), text ('tap --text \"Submit\"'), id ('tap --id btn'), or coords ('tap 100,200')",
        exit_code=EXIT_USAGE,
    )


DEFAULT_HOLD_MS = 500
DEFAULT_INTERVAL_MS = 100
VALUE_FLAGS = {"--text", "--id", "--snap", "--settle-timeout", "--count", "-n", "--interval"}


def _parse_hold_ms(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid hold duration: {raw}",
            hint="hold duration must be positive integer in milliseconds (e.g. --hold 500)",
            exit_code=EXIT_USAGE,
        )
    if val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid hold duration: {raw}",
            hint="hold duration must be positive integer in milliseconds (e.g. --hold 500)",
            exit_code=EXIT_USAGE,
        )
    return val


def _parse_count(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid tap count: {raw}",
            hint="count must be positive integer (e.g. --count 7)",
            exit_code=EXIT_USAGE,
        )
    if val <= 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid tap count: {raw}",
            hint="count must be positive integer (e.g. --count 7)",
            exit_code=EXIT_USAGE,
        )
    return val


def _parse_interval_ms(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid tap interval: {raw}",
            hint="interval must be non-negative integer in milliseconds (e.g. --interval 100)",
            exit_code=EXIT_USAGE,
        )
    if val < 0:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid tap interval: {raw}",
            hint="interval must be non-negative integer in milliseconds (e.g. --interval 100)",
            exit_code=EXIT_USAGE,
        )
    return val


def _has_positional_after(args: List[str], start_idx: int) -> bool:
    """Return True if another non-option target token exists at or after start_idx."""
    i = start_idx
    while i < len(args):
        tok = args[i]
        if tok in VALUE_FLAGS:
            i += 2
        elif tok.startswith("-"):
            i += 1
        else:
            return True
    return False


def _refresh_snapshot_for_query(
    adb: Adb,
    serial: str,
    prev_snapshot: Optional[Snapshot],
) -> Optional[Snapshot]:
    """Fetch a fresh live UI snapshot without clobbering cached OCR elements on busy screens."""
    try:
        refreshed = get_ui_snapshot(adb, serial=serial)
    except LlmadbError as err:
        if err.code == E_SECURE_OR_EMPTY:
            return None
        raise
    if (
        not refreshed.elements
        and prev_snapshot is not None
        and any(el.node_type == "ocr" for el in prev_snapshot.elements)
    ):
        # Restore cached OCR snapshot so busy/animating screen doesn't lose OCR targets
        save_snapshot(serial, prev_snapshot)
        return None
    return refreshed


def run_tap(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Execute tap (or hold) and optionally output settled UI."""
    # Parse arguments
    target_arg = ""
    text_query: Optional[str] = None
    id_query: Optional[str] = None
    expected_snap_id: Optional[int] = None
    hold_ms: Optional[int] = None
    count = 1
    interval_ms = DEFAULT_INTERVAL_MS
    no_ui = "--no-ui" in args
    diff_mode = "--diff" in args
    wait_settle = "--wait-settle" in args
    settle_timeout = 2.0

    has_query_target = any(
        a in ("--text", "--id") or a.startswith("--text=") or a.startswith("--id=")
        for a in args
    )

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--text":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --text requires argument", "specify text query", EXIT_USAGE)
            text_query = args[idx + 1]
            idx += 2
        elif a.startswith("--text="):
            text_query = a.split("=", 1)[1]
            idx += 1
        elif a == "--id":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --id requires argument", "specify short resource id", EXIT_USAGE)
            id_query = args[idx + 1]
            idx += 2
        elif a.startswith("--id="):
            id_query = a.split("=", 1)[1]
            idx += 1
        elif a in ("--count", "-n"):
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, f"option {a} requires integer", "specify tap count (e.g. --count 7)", EXIT_USAGE)
            count = _parse_count(args[idx + 1])
            idx += 2
        elif a.startswith("--count="):
            count = _parse_count(a.split("=", 1)[1])
            idx += 1
        elif a.startswith("-n") and len(a) > 2 and a[2:].isdigit():
            count = _parse_count(a[2:])
            idx += 1
        elif a == "--interval":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --interval requires integer", "specify interval in ms (e.g. --interval 100)", EXIT_USAGE)
            interval_ms = _parse_interval_ms(args[idx + 1])
            idx += 2
        elif a.startswith("--interval="):
            interval_ms = _parse_interval_ms(a.split("=", 1)[1])
            idx += 1
        elif a == "--snap":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --snap requires integer", "specify snapshot id", EXIT_USAGE)
            try:
                expected_snap_id = int(args[idx + 1])
            except ValueError:
                raise LlmadbError(E_USAGE, f"invalid snap id: {args[idx + 1]}", "snap must be integer", EXIT_USAGE)
            idx += 2
        elif a.startswith("--snap="):
            try:
                expected_snap_id = int(a.split("=", 1)[1])
            except ValueError:
                raise LlmadbError(E_USAGE, f"invalid snap id: {a}", "snap must be integer", EXIT_USAGE)
            idx += 1
        elif a == "--hold":
            if idx + 1 < len(args):
                next_arg = args[idx + 1]
                is_flag = next_arg.startswith("--") or (
                    next_arg.startswith("-") and not next_arg[1:].isdigit()
                )
                has_other_target = (
                    bool(target_arg)
                    or has_query_target
                    or _has_positional_after(args, idx + 2)
                )
                if not is_flag and "," not in next_arg and has_other_target:
                    hold_ms = _parse_hold_ms(next_arg)
                    idx += 2
                    continue
            hold_ms = DEFAULT_HOLD_MS
            idx += 1
        elif a.startswith("--hold="):
            hold_ms = _parse_hold_ms(a.split("=", 1)[1])
            idx += 1
        elif a == "--settle-timeout":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --settle-timeout requires float", "specify timeout in seconds", EXIT_USAGE)
            try:
                settle_timeout = float(args[idx + 1])
            except ValueError:
                raise LlmadbError(E_USAGE, f"invalid settle timeout: {args[idx + 1]}", "must be number", EXIT_USAGE)
            if settle_timeout < 0:
                raise LlmadbError(E_USAGE, f"invalid settle timeout: {args[idx + 1]}", "must be non-negative", EXIT_USAGE)
            idx += 2
        elif a.startswith("--settle-timeout="):
            try:
                settle_timeout = float(a.split("=", 1)[1])
            except ValueError:
                raise LlmadbError(E_USAGE, f"invalid settle timeout: {a}", "must be number", EXIT_USAGE)
            if settle_timeout < 0:
                raise LlmadbError(E_USAGE, f"invalid settle timeout: {a}", "must be non-negative", EXIT_USAGE)
            idx += 1
        elif a in ("--no-ui", "--diff", "--wait-settle"):
            idx += 1
        elif not target_arg and not a.startswith("-"):
            target_arg = a
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown tap option or extra argument '{a}'",
                hint="usage: llmadb tap <idx|--text X|--id Y|x,y> [--count N] [--interval MS] [--hold [MS]] [--snap N] [--diff] [--no-ui] [--wait-settle]",
                exit_code=EXIT_USAGE,
            )

    if hold_ms is not None and count > 1:
        raise LlmadbError(
            code=E_USAGE,
            message="cannot combine --hold with --count > 1",
            hint="use either --hold for long-press or --count for multi-tap",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    latest_snapshot = load_snapshot(target_serial)

    # For --text / --id without explicit --snap guard:
    # 1. If cache is missing or marked dirty (e.g., after --no-ui or launch/open), refresh live UI first.
    # 2. If cached lookup misses with E_NOT_FOUND (e.g., async dialog appeared), refresh once and retry.
    is_semantic_query = bool(text_query or id_query) and expected_snap_id is None
    refreshed_live = False

    if is_semantic_query and (latest_snapshot is None or latest_snapshot.dirty):
        fresh = _refresh_snapshot_for_query(adb, target_serial, latest_snapshot)
        if fresh is not None:
            latest_snapshot = fresh
        refreshed_live = True

    try:
        cx, cy, desc = resolve_tap_target(
            target_arg=target_arg,
            text_query=text_query,
            id_query=id_query,
            snapshot=latest_snapshot,
            expected_snap_id=expected_snap_id,
        )
    except LlmadbError as err:
        if is_semantic_query and not refreshed_live and err.code == E_NOT_FOUND:
            fresh = _refresh_snapshot_for_query(adb, target_serial, latest_snapshot)
            if fresh is not None:
                latest_snapshot = fresh
                cx, cy, desc = resolve_tap_target(
                    target_arg=target_arg,
                    text_query=text_query,
                    id_query=id_query,
                    snapshot=latest_snapshot,
                    expected_snap_id=expected_snap_id,
                )
            else:
                raise
        else:
            raise

    if hold_ms is not None:
        cmd_timeout = max(5.0, hold_ms / 1000.0 + 5.0)
        adb.run(
            ["shell", "input", "swipe", str(cx), str(cy), str(cx), str(cy), str(hold_ms)],
            serial=target_serial,
            timeout=cmd_timeout,
        )
    elif count > 1:
        tap_cmd = f"input tap {cx} {cy}"
        if interval_ms > 0:
            sleep_sec = interval_ms / 1000.0
            sleep_str = f"{sleep_sec:.3f}".rstrip("0").rstrip(".")
            script = "; ".join([tap_cmd] + [f"sleep {sleep_str}; {tap_cmd}"] * (count - 1))
        else:
            script = "; ".join([tap_cmd] * count)
        cmd_timeout = max(5.0, count * (interval_ms / 1000.0 + 0.5) + 5.0)
        adb.run(["shell", script], serial=target_serial, timeout=cmd_timeout)
    else:
        adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=target_serial, timeout=5.0)

    if no_ui:
        mark_snapshot_dirty(target_serial)
        if hold_ms is not None:
            suffix = f" (hold {hold_ms}ms)"
        elif count > 1:
            suffix = f" (x{count}, interval {interval_ms}ms)"
        else:
            suffix = ""
        sys.stdout.write(f"tapped {desc} @{cx},{cy}{suffix}\n")
        sys.stdout.flush()
        return 0

    # Wait for UI to settle and print updated UI
    new_snapshot = settle_ui(
        adb,
        serial=target_serial,
        timeout=settle_timeout,
        wait_settle=wait_settle,
        prev_snapshot=latest_snapshot,
    )
    if diff_mode:
        output = format_snapshot_diff(latest_snapshot, new_snapshot)
    else:
        output = new_snapshot.format_tree()

    emit_text(output, max_lines=max_lines)
    return 0
