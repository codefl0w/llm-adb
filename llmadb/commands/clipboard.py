"""Handler for 'clipboard' command and Unicode clipboard paste backend."""

import base64
import gzip
import os
import shlex
import tempfile
from typing import List, Optional, Tuple

from llmadb.adb import Adb
from llmadb.device import resolve_device
from llmadb.errors import E_UNSUPPORTED, E_USAGE, EXIT_USAGE, LlmadbError
from llmadb.output import emit_lines, emit_text

KEYCODE_PASTE = "279"
INLINE_B64_LIMIT = 4000

# Compiled from tools/LlmadbClip.java (javac -g:none -source 8 -target 8 + d8 --release --min-api 21)
_CLIP_DEX_SHA8 = "35409a1b"
_REMOTE_DEX_PATH = f"/data/local/tmp/llmadb_clip_{_CLIP_DEX_SHA8}.dex"
_REMOTE_PAYLOAD_PATH = "/data/local/tmp/llmadb_clip_in.b64"

_CLIP_DEX_GZ_B64 = (
    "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"
    "Pft2xD4+SuI/kl8Bm4BO/FwZAAA="
)

_CMD_CLIPBOARD_UNSUPPORTED_MARKERS = (
    "no shell command implementation",
    "unknown command",
    "can't find service",
    "not found",
    "inaccessible",
    "exception",
)


def _decode_helper_dex() -> bytes:
    """Decompress embedded LlmadbClip DEX bytes."""
    return gzip.decompress(base64.b64decode(_CLIP_DEX_GZ_B64))


def _ensure_helper_dex(adb: Adb, serial: str) -> bool:
    """Ensure read-only LlmadbClip DEX is present on device under /data/local/tmp."""
    chk = adb.run(
        ["shell", f"[ -r {_REMOTE_DEX_PATH} ] && echo OK"],
        serial=serial,
        timeout=5.0,
    )
    if chk.code == 0 and "OK" in chk.text:
        return True

    dex_bytes = _decode_helper_dex()
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".dex") as tf:
            tf.write(dex_bytes)
            tmp_path = tf.name

        push_res = adb.run(["push", tmp_path, _REMOTE_DEX_PATH], serial=serial, timeout=10.0)
        if push_res.code != 0:
            return False

        # Android 14+ enforces read-only permissions for dynamically loaded DEX files
        chmod_res = adb.run(["shell", "chmod", "444", _REMOTE_DEX_PATH], serial=serial, timeout=5.0)
        return chmod_res.code == 0
    except Exception:
        return False
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _run_helper(adb: Adb, serial: str, op: str, text: Optional[str] = None) -> Tuple[bool, str]:
    """Run LlmadbClip via app_process; returns (ok, payload_or_status)."""
    if not _ensure_helper_dex(adb, serial):
        return False, "failed to deploy clipboard helper dex"

    if op == "get":
        res = adb.run(
            ["shell", f"CLASSPATH={_REMOTE_DEX_PATH} app_process /system/bin LlmadbClip get"],
            serial=serial,
            timeout=8.0,
        )
        for line in res.text.splitlines():
            s = line.strip()
            if s.startswith("LLMADB_B64:"):
                b64 = s[len("LLMADB_B64:"):]
                try:
                    decoded = base64.b64decode(b64).decode("utf-8", errors="replace") if b64 else ""
                    return True, decoded
                except Exception as exc:
                    return False, f"failed to decode clipboard base64: {exc}"
        err = (res.stderr_text or res.text).strip()
        return False, err or "clipboard helper returned no data"

    payload_text = text or ""
    b64 = base64.b64encode(payload_text.encode("utf-8")).decode("ascii")

    if len(b64) <= INLINE_B64_LIMIT:
        arg_token = b64 if b64 else '""'
        cmd = f"CLASSPATH={_REMOTE_DEX_PATH} app_process /system/bin LlmadbClip {op} {arg_token}"
        res = adb.run(["shell", cmd], serial=serial, timeout=8.0)
    else:
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, suffix=".b64") as tf:
                tf.write(b64)
                tmp_path = tf.name
            push_res = adb.run(["push", tmp_path, _REMOTE_PAYLOAD_PATH], serial=serial, timeout=10.0)
            if push_res.code != 0:
                return False, "failed to push clipboard payload"
            cmd = (
                f"CLASSPATH={_REMOTE_DEX_PATH} app_process /system/bin LlmadbClip {op} @{_REMOTE_PAYLOAD_PATH}; "
                f"rc=$?; rm -f {_REMOTE_PAYLOAD_PATH}; exit $rc"
            )
            res = adb.run(["shell", cmd], serial=serial, timeout=10.0)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    lines = [line.strip() for line in res.text.splitlines()]
    if "LLMADB_OK" in lines:
        return True, "OK"
    if "LLMADB_CLIP_ONLY" in lines:
        return True, "CLIP_ONLY"
    err = (res.stderr_text or res.text).strip()
    return False, err or f"clipboard helper {op} failed"


def _cmd_clipboard_unsupported(combined: str) -> bool:
    low = combined.lower()
    return any(marker in low for marker in _CMD_CLIPBOARD_UNSUPPORTED_MARKERS)


def _cmd_clipboard_get(adb: Adb, serial: str) -> Tuple[bool, str]:
    """Opportunistic fallback to 'cmd clipboard get' on ROMs implementing it."""
    res = adb.run(["shell", "cmd", "clipboard", "get"], serial=serial, timeout=5.0)
    combined = f"{res.text}\n{res.stderr_text}"
    if res.code != 0 or _cmd_clipboard_unsupported(combined):
        return False, combined.strip()
    return True, res.text.rstrip("\r\n")


def _cmd_clipboard_set(adb: Adb, serial: str, text: str) -> bool:
    """Opportunistic fallback to 'cmd clipboard set text' on ROMs implementing it."""
    res = adb.run(
        ["shell", f"cmd clipboard set text {shlex.quote(text)}"],
        serial=serial,
        timeout=5.0,
    )
    combined = f"{res.text}\n{res.stderr_text}"
    if res.code != 0 or _cmd_clipboard_unsupported(combined):
        return False
    return True


def get_clipboard(adb: Adb, serial: str) -> str:
    """Read current plain-text clipboard content from device."""
    ok, val = _run_helper(adb, serial, "get")
    if ok:
        return val
    ok_cmd, val_cmd = _cmd_clipboard_get(adb, serial)
    if ok_cmd:
        return val_cmd
    raise LlmadbError(
        code=E_UNSUPPORTED,
        message=f"clipboard get is not supported on this device ({val})",
        hint="device blocked app_process clipboard helper and does not implement 'cmd clipboard'",
        exit_code=EXIT_USAGE,
    )


def set_clipboard(adb: Adb, serial: str, text: str) -> None:
    """Write UTF-8 plain text into device clipboard."""
    ok, detail = _run_helper(adb, serial, "set", text=text)
    if ok:
        return
    if _cmd_clipboard_set(adb, serial, text):
        return
    raise LlmadbError(
        code=E_UNSUPPORTED,
        message=f"clipboard set is not supported on this device ({detail})",
        hint="device blocked app_process clipboard helper and does not implement 'cmd clipboard'",
        exit_code=EXIT_USAGE,
    )


def paste_text(adb: Adb, serial: str, text: str) -> None:
    """Set device clipboard to text and paste into currently focused input field.

    Uses LlmadbClip 'set-paste' (clipboard + synthetic Ctrl+V with proper metaState/scanCodes)
    so pasting works across Native EditText, Jetpack Compose, WebView, and Flutter TextField.
    Falls back to KEYCODE_PASTE (279) if InputManager injection is unavailable.
    """
    ok, status = _run_helper(adb, serial, "set-paste", text=text)
    if ok:
        if status == "CLIP_ONLY":
            adb.run(["shell", "input", "keyevent", KEYCODE_PASTE], serial=serial, timeout=5.0)
        return

    if _cmd_clipboard_set(adb, serial, text):
        adb.run(["shell", "input", "keyevent", KEYCODE_PASTE], serial=serial, timeout=5.0)
        return

    raise LlmadbError(
        code=E_UNSUPPORTED,
        message=f"clipboard paste is not supported on this device ({status})",
        hint="device blocked clipboard helper; use standard ASCII text with 'llmadb type'",
        exit_code=EXIT_USAGE,
    )


def run_clipboard(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'clipboard [get|set "<text>"]' command."""
    if not args or args == ["get"]:
        target_serial = resolve_device(adb, explicit_serial=serial)
        content = get_clipboard(adb, serial=target_serial)
        emit_text(content, max_lines=max_lines)
        return 0

    sub = args[0]
    if sub == "get":
        raise LlmadbError(
            code=E_USAGE,
            message=f"unexpected argument for clipboard get: '{args[1]}'",
            hint="usage: llmadb clipboard [get|set \"<text>\"]",
            exit_code=EXIT_USAGE,
        )

    if sub == "set":
        rest = args[1:]
        end_of_opts = False
        text_val: Optional[str] = None
        for a in rest:
            if not end_of_opts and a == "--":
                end_of_opts = True
                continue
            if not end_of_opts and a.startswith("-"):
                raise LlmadbError(
                    code=E_USAGE,
                    message=f"unknown clipboard set option '{a}'",
                    hint='usage: llmadb clipboard set [--] "<text>"',
                    exit_code=EXIT_USAGE,
                )
            if text_val is None:
                text_val = a
            else:
                raise LlmadbError(
                    code=E_USAGE,
                    message=f"unexpected extra argument '{a}'",
                    hint='quote text containing spaces: llmadb clipboard set "hello world"',
                    exit_code=EXIT_USAGE,
                )

        if text_val is None:
            raise LlmadbError(
                code=E_USAGE,
                message="missing text argument for clipboard set",
                hint='usage: llmadb clipboard set "<text>"',
                exit_code=EXIT_USAGE,
            )

        target_serial = resolve_device(adb, explicit_serial=serial)
        set_clipboard(adb, serial=target_serial, text=text_val)
        emit_lines([f"clipboard set ({len(text_val)} chars)"], max_lines=max_lines)
        return 0

    raise LlmadbError(
        code=E_USAGE,
        message=f"unknown clipboard subcommand '{sub}'",
        hint='usage: llmadb clipboard [get|set "<text>"]',
        exit_code=EXIT_USAGE,
    )
