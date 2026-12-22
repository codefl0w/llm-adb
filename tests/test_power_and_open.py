"""Tests for 'wake', 'unlock', 'launch --stop', and 'open' commands."""

import pytest

from llmadb.adb import Result as AdbResult
from llmadb.commands.launch import run_launch, run_open
from llmadb.commands.power import (
    PowerLockState,
    parse_power_lock_state,
    run_unlock,
    run_wake,
)
from llmadb.errors import (
    E_ADB,
    E_DEVICE_STATE,
    E_NOT_FOUND,
    E_UNSUPPORTED,
    E_USAGE,
    EXIT_ADB,
    EXIT_DEVICE_STATE,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    LlmadbError,
)


def test_parse_power_lock_state_android17_and_legacy():
    a17_asleep = """
  mWakefulness=Dozing
  mStayOn=false
mWakefulness=3
    KeyguardServiceDelegate
      showing=true
      inputRestricted=true
      occluded=false
__STAY_SETTING__
0
"""
    st = parse_power_lock_state(a17_asleep)
    assert st.wakefulness == "Dozing"
    assert st.awake is False
    assert st.locked is True
    assert st.stay_awake is False

    a17_awake = """
  mWakefulness=Awake
  mStayOn=true
    KeyguardServiceDelegate
      showing=false
      inputRestricted=false
__STAY_SETTING__
7
"""
    st2 = parse_power_lock_state(a17_awake)
    assert st2.wakefulness == "Awake"
    assert st2.awake is True
    assert st2.locked is False
    assert st2.stay_awake is True

    legacy_locked = """
  mWakefulness=Awake
  mShowingLockscreen=true
__STAY_SETTING__
2
"""
    st3 = parse_power_lock_state(legacy_locked)
    assert st3.locked is True
    assert st3.stay_awake is True


def test_run_wake_basic_and_stay_awake(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.power.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.power.time.sleep", lambda _: None)
    monkeypatch.setattr(
        "llmadb.commands.power.query_power_lock_state",
        lambda adb, serial: PowerLockState("Awake", False, True),
    )

    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_wake(["--stay-awake"], RecAdb()) == 0
    assert ["shell", "svc", "power", "stayon", "true"] in calls
    assert ["shell", "input", "keyevent", "224"] in calls
    assert "wakefulness=Awake locked=false stay_awake=true" in capsys.readouterr().out

    calls.clear()
    assert run_wake(["--stay-awake", "usb"], RecAdb()) == 0
    assert ["shell", "svc", "power", "stayon", "usb"] in calls

    calls.clear()
    assert run_wake(["--stay-awake=off"], RecAdb()) == 0
    assert ["shell", "svc", "power", "stayon", "false"] in calls


def test_run_unlock_dismiss_pin_and_error_paths(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.power.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.power.time.sleep", lambda _: None)
    monkeypatch.setattr("llmadb.commands.power.detect_window_state", lambda adb, serial=None: ("", 1080, 2400, []))

    # Case 1: Unlocked directly by wm dismiss-keyguard
    monkeypatch.setattr(
        "llmadb.commands.power.query_power_lock_state",
        lambda adb, serial: PowerLockState("Awake", False, False),
    )
    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_unlock([], RecAdb()) == 0
    assert ["shell", "input", "keyevent", "224"] in calls
    assert ["shell", "wm", "dismiss-keyguard"] in calls
    assert "unlocked wakefulness=Awake locked=false stay_awake=false" in capsys.readouterr().out

    # Case 2: Locked with PIN -> enters PIN and unlocks
    states = iter([
        PowerLockState("Awake", True, True),
        PowerLockState("Awake", False, True),
    ])
    monkeypatch.setattr("llmadb.commands.power.query_power_lock_state", lambda adb, serial: next(states))
    calls.clear()
    assert run_unlock(["1234", "--stay-awake"], RecAdb()) == 0
    assert ["shell", "svc", "power", "stayon", "true"] in calls
    assert ["shell", "input text 1234; input keyevent 66"] in calls
    assert "unlocked wakefulness=Awake locked=false stay_awake=true" in capsys.readouterr().out

    # Case 3: Still locked without PIN -> tries swipe, then raises E_DEVICE_STATE
    monkeypatch.setattr(
        "llmadb.commands.power.query_power_lock_state",
        lambda adb, serial: PowerLockState("Awake", True, False),
    )
    calls.clear()
    with pytest.raises(LlmadbError) as exc:
        run_unlock([], RecAdb())
    assert exc.value.code == E_DEVICE_STATE
    assert exc.value.exit_code == EXIT_DEVICE_STATE
    assert any(c[:3] == ["shell", "input", "swipe"] for c in calls)

    # Case 4: Wrong PIN -> tries bouncer + swipe + PIN, still locked -> raises E_DEVICE_STATE
    with pytest.raises(LlmadbError) as exc2:
        run_unlock(["0000"], RecAdb())
    assert exc2.value.code == E_DEVICE_STATE
    assert exc2.value.exit_code == EXIT_DEVICE_STATE

    # Case 5: Non-ASCII PIN -> E_UNSUPPORTED (exit 2)
    with pytest.raises(LlmadbError) as exc3:
        run_unlock(["şifre"], RecAdb())
    assert exc3.value.code == E_UNSUPPORTED
    assert exc3.value.exit_code == EXIT_USAGE


def test_wake_and_unlock_validation():
    class FailAdb:
        def run(self, args, **kwargs):
            raise AssertionError("adb should not be called on usage error")

    for bad_wake in (["--unknown"], ["--stay-awake=invalid"], ["extra"]):
        with pytest.raises(LlmadbError) as exc:
            run_wake(bad_wake, FailAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE

    for bad_unlock in (["--unknown"], ["--stay-awake=bad"], ["1234", "extra"]):
        with pytest.raises(LlmadbError) as exc:
            run_unlock(bad_unlock, FailAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE


def test_launch_with_stop_cold_restart(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.launch.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.launch.resolve_launcher_component", lambda adb, pkg, serial: "com.example.app/.MainActivity")
    monkeypatch.setattr("llmadb.commands.launch.get_current_state", lambda adb, serial=None: "com.example.app/.MainActivity rot=0 keyboard=hidden")
    monkeypatch.setattr("llmadb.commands.launch.time.sleep", lambda _: None)

    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"Starting: Intent { cmp=com.example.app/.MainActivity }\n", stderr=b"", code=0)

    assert run_launch(["--stop", "com.example.app"], RecAdb()) == 0
    assert calls[0] == ["shell", "am", "force-stop", "com.example.app"]
    assert calls[1] == ["shell", "am start -n com.example.app/.MainActivity"]
    assert "com.example.app/.MainActivity" in capsys.readouterr().out

    # Also supports trailing --stop, pkg/activity form, and shell-quoted inner classes with '$'
    calls.clear()
    monkeypatch.setattr("llmadb.commands.launch.resolve_launcher_component", lambda adb, pkg, serial: pkg)
    assert run_launch(["com.example.app/.Deep$Inner", "--stop"], RecAdb()) == 0
    assert calls[0] == ["shell", "am", "force-stop", "com.example.app"]
    assert calls[1] == ["shell", "am start -n 'com.example.app/.Deep$Inner'"]


def test_open_url_and_deep_links(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.launch.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.launch.get_current_state", lambda adb, serial=None: "com.android.chrome/.Main rot=0 keyboard=hidden")
    monkeypatch.setattr("llmadb.commands.launch.time.sleep", lambda _: None)

    calls = []

    class OkAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(
                stdout=b"Starting: Intent { act=android.intent.action.VIEW dat=https://example.com/... }\n"
                       b"Warning: Activity not started, intent has been delivered to currently running top-most instance.\n",
                stderr=b"",
                code=0,
            )

    url = "https://example.com/oauth/callback?code=abc123&state=xyz"
    assert run_open([url, "--pkg", "com.android.chrome"], OkAdb()) == 0
    assert len(calls) == 1
    cmd_str = calls[0][1]
    assert "am start -a android.intent.action.VIEW -d" in cmd_str
    assert f"'{url}'" in cmd_str  # Properly shell-quoted so '&' is not interpreted by remote sh
    assert "-p com.android.chrome" in cmd_str
    assert "com.android.chrome/.Main" in capsys.readouterr().out

    class UnresolvedAdb:
        def run(self, args, **kwargs):
            return AdbResult(
                stdout=b"Starting: Intent { act=android.intent.action.VIEW dat=nosuchscheme://foo }\n"
                       b"Error: Activity not started, unable to resolve Intent { act=android.intent.action.VIEW dat=nosuchscheme://foo }\n",
                stderr=b"",
                code=0,
            )

    with pytest.raises(LlmadbError) as exc:
        run_open(["nosuchscheme://foo"], UnresolvedAdb())
    assert exc.value.code == E_NOT_FOUND
    assert exc.value.exit_code == EXIT_NOT_FOUND

    class ErrAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=b"Error: Bad intent\n", stderr=b"", code=1)

    with pytest.raises(LlmadbError) as exc2:
        run_open(["myapp://test"], ErrAdb())
    assert exc2.value.code == E_ADB
    assert exc2.value.exit_code == EXIT_ADB

    # Validation errors
    for bad in ([], ["example.com"], ["--unknown", "https://a.com"], ["https://a.com", "--pkg"], ["https://a.com", "extra"]):
        with pytest.raises(LlmadbError) as exc3:
            run_open(bad, OkAdb())
        assert exc3.value.code == E_USAGE
        assert exc3.value.exit_code == EXIT_USAGE
