"""Handlers for 'wake' and 'unlock' commands (display wake, keyguard dismissal, PIN, stay-awake)."""

import re
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.cache import invalidate_snapshot
from llmadb.commands.input import escape_input_text
from llmadb.commands.ui import detect_window_state
from llmadb.device import resolve_device
from llmadb.errors import (
    E_DEVICE_STATE,
    E_UNSUPPORTED,
    E_USAGE,
    EXIT_DEVICE_STATE,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_lines

KEYCODE_WAKEUP = "224"
KEYCODE_ENTER = "66"

WAKEFULNESS_RE = re.compile(r"\bmWakefulness=(Awake|Asleep|Dozing|Dreaming)\b")
STAY_ON_RE = re.compile(r"\bmStayOn=(true|false)\b")
LEGACY_LOCK_RE = re.compile(r"\b(?:mShowingLockscreen|isStatusBarKeyguard|mDreamingLockscreen)=(true|false)\b")

VALID_STAY_AWAKE_MODES = {
    "on": "true",
    "true": "true",
    "1": "true",
    "off": "false",
    "false": "false",
    "0": "false",
    "usb": "usb",
    "ac": "ac",
    "wireless": "wireless",
    "dock": "dock",
}


@dataclass
class PowerLockState:
    wakefulness: str
    locked: bool
    stay_awake: bool

    @property
    def awake(self) -> bool:
        return self.wakefulness == "Awake"

    def format_line(self, prefix: str = "") -> str:
        base = (
            f"wakefulness={self.wakefulness} "
            f"locked={'true' if self.locked else 'false'} "
            f"stay_awake={'true' if self.stay_awake else 'false'}"
        )
        return f"{prefix} {base}".strip()


def parse_power_lock_state(dumpsys_text: str) -> PowerLockState:
    """Parse batched dumpsys power + window policy + settings output."""
    m_wake = WAKEFULNESS_RE.search(dumpsys_text)
    wakefulness = m_wake.group(1) if m_wake else "unknown"

    stay_awake = False
    m_stay = STAY_ON_RE.search(dumpsys_text)
    if m_stay and m_stay.group(1) == "true":
        stay_awake = True

    in_keyguard_delegate = False
    delegate_showing: Optional[bool] = None
    delegate_restricted: Optional[bool] = None
    stay_setting_next = False

    for line in dumpsys_text.splitlines():
        stripped = line.strip()
        if stripped == "__STAY_SETTING__":
            stay_setting_next = True
            continue
        if stay_setting_next:
            stay_setting_next = False
            if stripped not in ("", "0", "null"):
                stay_awake = True
            continue

        if "KeyguardServiceDelegate" in stripped:
            in_keyguard_delegate = True
            continue
        if in_keyguard_delegate:
            if stripped.startswith("showing="):
                delegate_showing = stripped.split("=", 1)[1].strip() == "true"
            elif stripped.startswith("inputRestricted="):
                delegate_restricted = stripped.split("=", 1)[1].strip() == "true"
            elif stripped.startswith("userId=") or stripped == "--":
                in_keyguard_delegate = False

    if delegate_showing is not None or delegate_restricted is not None:
        locked = bool(delegate_showing) or bool(delegate_restricted)
    else:
        legacy_matches = LEGACY_LOCK_RE.findall(dumpsys_text)
        locked = any(val == "true" for val in legacy_matches)

    return PowerLockState(
        wakefulness=wakefulness,
        locked=locked,
        stay_awake=stay_awake,
    )


def query_power_lock_state(adb: Adb, serial: str) -> PowerLockState:
    """Query display wakefulness, keyguard lock state, and stay-awake setting in one shell call."""
    cmd = (
        "dumpsys power | grep -E 'mWakefulness=|mStayOn='; "
        "dumpsys window policy | grep -A 8 'KeyguardServiceDelegate'; "
        "dumpsys window | grep -E 'mShowingLockscreen=|isStatusBarKeyguard=|mDreamingLockscreen=' | head -n 6; "
        "echo __STAY_SETTING__; "
        "settings get global stay_on_while_plugged_in"
    )
    res = adb.run(["shell", cmd], serial=serial, timeout=5.0)
    return parse_power_lock_state(res.text)


def set_stay_awake(adb: Adb, serial: str, mode: str) -> None:
    """Configure Android 'stay awake while plugged in' via svc power stayon."""
    svc_arg = VALID_STAY_AWAKE_MODES.get(mode.lower())
    if not svc_arg:
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid --stay-awake value '{mode}'",
            hint="valid values: on, off, true, false, usb, ac, wireless, dock",
            exit_code=EXIT_USAGE,
        )
    adb.run(["shell", "svc", "power", "stayon", svc_arg], serial=serial, timeout=5.0, check=True)


def _swipe_up_lockscreen(adb: Adb, serial: str) -> None:
    """Perform a bottom-to-top swipe to dismiss swipe keyguard or reveal PIN bouncer."""
    _, w, h, _ = detect_window_state(adb, serial=serial)
    width = w if w > 0 else 1080
    height = h if h > 0 else 1920
    cx = width // 2
    y1 = int(height * 0.85)
    y2 = int(height * 0.25)
    adb.run(["shell", "input", "swipe", str(cx), str(y1), str(cx), str(y2), "300"], serial=serial, timeout=5.0)


def _enter_pin(adb: Adb, serial: str, pin: str) -> None:
    """Enter lockscreen PIN/password and press ENTER."""
    if not pin.isascii():
        raise LlmadbError(
            code=E_UNSUPPORTED,
            message="non-ASCII lockscreen PIN/password is not supported by Android input text",
            hint="use an ASCII PIN or password",
            exit_code=EXIT_USAGE,
        )
    escaped = escape_input_text(pin)
    adb.run(["shell", f"input text {escaped}; input keyevent {KEYCODE_ENTER}"], serial=serial, timeout=5.0)


def _parse_stay_awake_option(args: List[str], idx: int) -> Tuple[str, int]:
    """Parse '--stay-awake [mode]' or '--stay-awake=mode' and return (svc_mode, next_idx)."""
    a = args[idx]
    if a.startswith("--stay-awake="):
        raw = a.split("=", 1)[1].lower()
        if raw not in VALID_STAY_AWAKE_MODES:
            raise LlmadbError(
                code=E_USAGE,
                message=f"invalid --stay-awake value '{raw}'",
                hint="valid values: on, off, true, false, usb, ac, wireless, dock",
                exit_code=EXIT_USAGE,
            )
        return raw, idx + 1

    # Consume next token as stay-awake mode only if it is a valid mode keyword
    if idx + 1 < len(args) and args[idx + 1].lower() in VALID_STAY_AWAKE_MODES:
        return args[idx + 1].lower(), idx + 2
    return "true", idx + 1


def run_wake(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'wake [--stay-awake [on|off|usb|ac|wireless|dock]]' command."""
    stay_awake_mode: Optional[str] = None

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--stay-awake" or a.startswith("--stay-awake="):
            stay_awake_mode, idx = _parse_stay_awake_option(args, idx)
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown wake option '{a}'",
                hint="usage: llmadb wake [--stay-awake [on|off|usb|ac|wireless|dock]]",
                exit_code=EXIT_USAGE,
            )

    target_serial = resolve_device(adb, explicit_serial=serial)
    if stay_awake_mode is not None:
        set_stay_awake(adb, serial=target_serial, mode=stay_awake_mode)

    adb.run(["shell", "input", "keyevent", KEYCODE_WAKEUP], serial=target_serial, timeout=5.0)
    time.sleep(0.25)
    state = query_power_lock_state(adb, serial=target_serial)
    emit_lines([state.format_line()], max_lines=max_lines)
    return 0


def run_unlock(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'unlock [PIN] [--stay-awake [on|off|usb|ac|wireless|dock]]' command."""
    pin: Optional[str] = None
    stay_awake_mode: Optional[str] = None
    end_of_opts = False

    idx = 0
    while idx < len(args):
        a = args[idx]
        if not end_of_opts and a == "--":
            end_of_opts = True
            idx += 1
            continue
        if not end_of_opts and (a == "--stay-awake" or a.startswith("--stay-awake=")):
            stay_awake_mode, idx = _parse_stay_awake_option(args, idx)
            continue
        if not end_of_opts and a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown unlock option '{a}'",
                hint="usage: llmadb unlock [PIN] [--stay-awake [on|off|usb|ac|wireless|dock]]",
                exit_code=EXIT_USAGE,
            )
        if pin is None:
            pin = a
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint="usage: llmadb unlock [PIN] [--stay-awake [on|off|usb|ac|wireless|dock]]",
                exit_code=EXIT_USAGE,
            )

    if pin is not None and not pin.isascii():
        raise LlmadbError(
            code=E_UNSUPPORTED,
            message="non-ASCII lockscreen PIN/password is not supported by Android input text",
            hint="use an ASCII PIN or password",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    if stay_awake_mode is not None:
        set_stay_awake(adb, serial=target_serial, mode=stay_awake_mode)

    # 1. Wake screen and request keyguard dismissal
    adb.run(["shell", "input", "keyevent", KEYCODE_WAKEUP], serial=target_serial, timeout=5.0)
    time.sleep(0.25)
    adb.run(["shell", "wm", "dismiss-keyguard"], serial=target_serial, timeout=5.0)
    time.sleep(0.3)

    state = query_power_lock_state(adb, serial=target_serial)

    # 2. If still locked, enter PIN or try swipe-up fallback
    if state.locked:
        if pin is not None:
            _enter_pin(adb, serial=target_serial, pin=pin)
            time.sleep(0.4)
            state = query_power_lock_state(adb, serial=target_serial)
            # Fallback if bouncer wasn't visible yet (e.g. Android 7-10 where swipe opens bouncer)
            if state.locked:
                _swipe_up_lockscreen(adb, serial=target_serial)
                time.sleep(0.4)
                _enter_pin(adb, serial=target_serial, pin=pin)
                time.sleep(0.4)
                state = query_power_lock_state(adb, serial=target_serial)
            if state.locked:
                raise LlmadbError(
                    code=E_DEVICE_STATE,
                    message="device remained locked after PIN entry",
                    hint="verify PIN/password or unlock device manually",
                    exit_code=EXIT_DEVICE_STATE,
                )
        else:
            _swipe_up_lockscreen(adb, serial=target_serial)
            time.sleep(0.4)
            state = query_power_lock_state(adb, serial=target_serial)
            if state.locked:
                raise LlmadbError(
                    code=E_DEVICE_STATE,
                    message="device is still locked (secure keyguard active)",
                    hint="provide PIN/password via 'llmadb unlock <PIN>'",
                    exit_code=EXIT_DEVICE_STATE,
                )

    invalidate_snapshot(target_serial)
    emit_lines([state.format_line("unlocked")], max_lines=max_lines)
    return 0
