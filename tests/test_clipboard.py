"""Tests for 'clipboard' command and embedded LlmadbClip helper backend."""

import base64
import hashlib
import pytest

from llmadb.adb import Result as AdbResult
from llmadb.commands.clipboard import (
    INLINE_B64_LIMIT,
    _CLIP_DEX_SHA8,
    _decode_helper_dex,
    get_clipboard,
    paste_text,
    run_clipboard,
    set_clipboard,
)
from llmadb.errors import E_UNSUPPORTED, E_USAGE, EXIT_USAGE, LlmadbError


def test_embedded_helper_dex_integrity():
    dex_bytes = _decode_helper_dex()
    assert dex_bytes.startswith(b"dex\n03")
    assert hashlib.sha256(dex_bytes).hexdigest()[:8] == _CLIP_DEX_SHA8


def test_get_clipboard_via_helper_utf8_roundtrip():
    expected = "Merhaba çğıöşü 🚀\n日本語 Line 2"
    b64 = base64.b64encode(expected.encode("utf-8")).decode("ascii")

    class MockAdb:
        def run(self, args, **kwargs):
            cmd = " ".join(args)
            if "echo OK" in cmd:
                return AdbResult(stdout=b"OK\n", stderr=b"", code=0)
            if "LlmadbClip get" in cmd:
                return AdbResult(stdout=f"ART warning noise\nLLMADB_B64:{b64}\n".encode("utf-8"), stderr=b"", code=0)
            raise AssertionError(f"unexpected adb call: {args}")

    assert get_clipboard(MockAdb(), "emu1") == expected


def test_get_clipboard_fallback_to_cmd_and_unsupported():
    class CmdFallbackAdb:
        def run(self, args, **kwargs):
            cmd = " ".join(args)
            if "echo OK" in cmd:
                return AdbResult(stdout=b"", stderr=b"", code=1)
            if args[0] == "push":
                return AdbResult(stdout=b"", stderr=b"Permission denied", code=1)
            if "cmd clipboard get" in cmd:
                return AdbResult(stdout=b"Fallback text\n", stderr=b"", code=0)
            return AdbResult(stdout=b"", stderr=b"", code=1)

    assert get_clipboard(CmdFallbackAdb(), "emu1") == "Fallback text"

    class BrokenAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=b"No shell command implementation.\n", stderr=b"", code=1)

    with pytest.raises(LlmadbError) as exc:
        get_clipboard(BrokenAdb(), "emu1")
    assert exc.value.code == E_UNSUPPORTED
    assert exc.value.exit_code == EXIT_USAGE


def test_set_clipboard_inline_empty_and_large_payload():
    calls = []

    class MockAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            cmd = " ".join(args)
            if "echo OK" in cmd:
                return AdbResult(stdout=b"OK\n", stderr=b"", code=0)
            if args[0] == "push":
                return AdbResult(stdout=b"1 file pushed", stderr=b"", code=0)
            if "LlmadbClip set" in cmd:
                return AdbResult(stdout=b"LLMADB_OK\n", stderr=b"", code=0)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    # Empty string
    set_clipboard(MockAdb(), "emu1", "")
    assert 'LlmadbClip set ""' in calls[-1][1]

    # Large payload (> INLINE_B64_LIMIT) uses pushed @file and cleans up remote temp file
    large_text = "çğıöşü" * (INLINE_B64_LIMIT // 2)
    set_clipboard(MockAdb(), "emu1", large_text)
    assert any(c[0] == "push" and "/data/local/tmp/llmadb_clip_in.b64" in c for c in calls)
    assert "@/data/local/tmp/llmadb_clip_in.b64" in calls[-1][1]
    assert "rm -f /data/local/tmp/llmadb_clip_in.b64" in calls[-1][1]


def test_paste_text_set_paste_and_clip_only_fallback():
    calls_ok = []

    class OkAdb:
        def run(self, args, **kwargs):
            calls_ok.append(args)
            cmd = " ".join(args)
            if "echo OK" in cmd:
                return AdbResult(stdout=b"OK\n", stderr=b"", code=0)
            if "LlmadbClip set-paste" in cmd:
                return AdbResult(stdout=b"LLMADB_OK\n", stderr=b"", code=0)
            raise AssertionError(f"unexpected call: {args}")

    paste_text(OkAdb(), "emu1", "Merhaba 🚀")
    assert any("LlmadbClip set-paste" in " ".join(c) for c in calls_ok)
    assert not any("279" in c for c in calls_ok)

    calls_clip_only = []

    class ClipOnlyAdb:
        def run(self, args, **kwargs):
            calls_clip_only.append(args)
            cmd = " ".join(args)
            if "echo OK" in cmd:
                return AdbResult(stdout=b"OK\n", stderr=b"", code=0)
            if "LlmadbClip set-paste" in cmd:
                return AdbResult(stdout=b"LLMADB_CLIP_ONLY\n", stderr=b"", code=0)
            if args == ["shell", "input", "keyevent", "279"]:
                return AdbResult(stdout=b"", stderr=b"", code=0)
            raise AssertionError(f"unexpected call: {args}")

    paste_text(ClipOnlyAdb(), "emu1", "Merhaba 🚀")
    assert calls_clip_only[-1] == ["shell", "input", "keyevent", "279"]


def test_run_clipboard_cli(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.clipboard.resolve_device", lambda adb, explicit_serial=None: "emu1")
    store = {"val": "Hello Dünya"}
    monkeypatch.setattr("llmadb.commands.clipboard.get_clipboard", lambda adb, serial: store["val"])
    monkeypatch.setattr("llmadb.commands.clipboard.set_clipboard", lambda adb, serial, text: store.__setitem__("val", text))

    class DummyAdb:
        pass

    assert run_clipboard([], DummyAdb()) == 0
    assert capsys.readouterr().out == "Hello Dünya\n"

    assert run_clipboard(["get"], DummyAdb()) == 0
    assert capsys.readouterr().out == "Hello Dünya\n"

    assert run_clipboard(["set", "Merhaba çğıöşü 🚀"], DummyAdb()) == 0
    assert "clipboard set (16 chars)" in capsys.readouterr().out
    assert store["val"] == "Merhaba çğıöşü 🚀"

    assert run_clipboard(["set", "--", "-flag"], DummyAdb()) == 0
    assert store["val"] == "-flag"

    assert run_clipboard(["set", ""], DummyAdb()) == 0
    assert store["val"] == ""

    for bad in (["bad"], ["get", "extra"], ["set"], ["set", "a", "b"], ["set", "--unknown"]):
        with pytest.raises(LlmadbError) as exc:
            run_clipboard(bad, DummyAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE
