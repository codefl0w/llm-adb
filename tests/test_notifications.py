"""Tests for toast capture and 'notifications' command."""

import json
import pytest

from llmadb.adb import Result as AdbResult
from llmadb.commands.notifications import (
    format_notification_line,
    parse_notifications,
    query_notifications,
    run_notifications,
)
from llmadb.errors import E_USAGE, EXIT_USAGE, LlmadbError
from llmadb.uitree import parse_toasts, parse_window_state


SAMPLE_DUMPSYS_NOTIF = """Current Notification Manager state:
  Toast Queue:
    TextToastRecord{a44d6ef 5752:com.android.settings/1000 isSystemToast=true token=android.os.BinderProxy@4a685fc text=You are now 3 steps away from being a developer. duration=0}

  Notification List:
    NotificationRecord(0x0bb05af9: pkg=com.android.shell user=UserHandle{0} id=2020 tag=llmadb_test_otp importance=3 key=0|com.android.shell|2020|llmadb_test_otp|2000: Notification(channel=shell_cmd shortcut=null flags=0 category=msg vis=PRIVATE template=null))
      flags=0
      notification=
            when=1797942008207/1797942008207
            tickerText=null
            extras={
                android.title=String (OTP Verification)
                android.text=SpannableString (Your code (OTP) is 847291. Valid for 5 minutes.)
                android.subText=String (Security)
            }
      publicNotification=
            extras={
                android.title=String (Redacted Public Title)
                android.text=String (Contents hidden)
            }
      stats=SingleNotificationStats{posttimeElapsedMs=3728564}
    NotificationRecord(0x0d7981b0: pkg=com.android.systemui user=UserHandle{0} id=1397773634 tag=public:253,80 importance=2 key=0|com.android.systemui|1397773634|public:253,80|10190: Notification(channel=DSK flags=LOCAL_ONLY|ONGOING_EVENT category=sys actions=2 vis=PUBLIC template=android.app.Notification$BigTextStyle))
      flags=LOCAL_ONLY|ONGOING_EVENT
      notification=
            when=1797890040460/1797890040460
            tickerText=null
            actions={
                [0] "Explore" -> PendingIntent{1}
                [1] "Eject" -> PendingIntent{2}
              }
            extras={
                android.title=String (Virtual SD card)
                android.text=String (Short summary)
                android.bigText=String (For storing photos, videos, music and more)
            }
      publicNotification=
            None
      stats=SingleNotificationStats{posttimeElapsedMs=37322}

  Notification History:
    NotificationRecord(0x9999: pkg=com.old.app user=UserHandle{0} id=1 tag=null importance=2 key=0|com.old.app|1|null|100: Notification(flags=0))
      notification=
            extras={
                android.title=String (Old Archived)
                android.text=String (Should not be returned)
            }
"""


def test_parse_toasts_android17_text_record():
    toasts = parse_toasts(SAMPLE_DUMPSYS_NOTIF)
    assert toasts == ['! toast "You are now 3 steps away from being a developer." (pkg=com.android.settings)']


def test_parse_toasts_custom_legacy_redacted_and_window_fallback():
    custom = "    CustomToastRecord{12ab34 900:com.example.shop/10222 token=abc}"
    assert parse_toasts(custom) == ["! toast active (pkg=com.example.shop, custom view)"]

    legacy = "    ToastRecord{99aa11 callback=abc pkg=com.legacy.app duration=1}"
    assert parse_toasts(legacy) == ["! toast active (pkg=com.legacy.app)"]

    redacted = "    TextToastRecord{a1b2c3 123:com.app.secret/10100 text=<redacted> duration=0}"
    assert parse_toasts(redacted) == ["! toast active (pkg=com.app.secret)"]

    win_visible = """
  Window #2 Window{731f30b u0 Toast}:
    mOwnerUid=10190 showForAllUsers=false package=com.android.systemui appop=TOAST_WINDOW
    mHasSurface=true isReadyForDisplay()=true
    isOnScreen=true
"""
    assert parse_toasts(win_visible) == ["! toast active (pkg=com.android.systemui)"]

    win_hidden = """
  Window #2 Window{731f30b u0 Toast}:
    package=com.android.systemui
    mHasSurface=true
    isOnScreen=false
"""
    assert parse_toasts(win_hidden) == []


def test_parse_window_state_surfaces_toast_without_overlay_duplicate():
    dumpsys = """
    cur=1080x2400
    mCurrentFocus=Window{111 u0 com.android.settings/com.android.settings.SubSettings}
    InputWindowHandle=Window{222 u0 Toast}, layer=21000, frame=[120,2116,960,2274], visible=true
  Toast Queue:
    TextToastRecord{a44d6ef 5752:com.android.settings/1000 text=Copied to clipboard duration=0}
"""
    pkg, w, h, warnings = parse_window_state(dumpsys)
    assert pkg == "com.android.settings"
    assert (w, h) == (1080, 2400)
    assert '! toast "Copied to clipboard" (pkg=com.android.settings)' in warnings
    assert not any('overlay window="Toast"' in warn for warn in warnings)


def test_parse_notifications_extracts_active_records_and_skips_public_and_history():
    items = parse_notifications(SAMPLE_DUMPSYS_NOTIF)
    assert len(items) == 2

    otp = items[0]
    assert otp.pkg == "com.android.shell"
    assert otp.id == 2020
    assert otp.tag == "llmadb_test_otp"
    assert otp.title == "OTP Verification"
    assert otp.text == "Your code (OTP) is 847291. Valid for 5 minutes."
    assert otp.sub_text == "Security"
    assert otp.category == "msg"
    assert otp.ongoing is False

    sd = items[1]
    assert sd.pkg == "com.android.systemui"
    assert sd.title == "Virtual SD card"
    assert sd.text == "Short summary"
    assert sd.big_text == "For storing photos, videos, music and more"
    assert sd.ongoing is True
    assert sd.actions == ["Explore", "Eject"]

    line1 = format_notification_line(1, otp)
    assert '[com.android.shell] "OTP Verification" - "Your code (OTP) is 847291. Valid for 5 minutes." [sub=Security]' in line1
    line2 = format_notification_line(2, sd)
    assert '"For storing photos, videos, music and more"' in line2
    assert "[ongoing actions=Explore,Eject]" in line2


def test_query_notifications_legacy_android7_fallback():
    calls = []

    class LegacyAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            if "--noredact" in args:
                return AdbResult(stdout=b"Current Notification Manager state:\n  Filter: --noredact\n", stderr=b"", code=0)
            return AdbResult(stdout=SAMPLE_DUMPSYS_NOTIF.encode("utf-8"), stderr=b"", code=0)

    items = query_notifications(LegacyAdb(), serial="emu1", pkg_filter="shell")
    assert len(calls) == 2
    assert len(items) == 1
    assert items[0].pkg == "com.android.shell"


def test_run_notifications_text_json_empty_and_validation(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.notifications.resolve_device", lambda adb, explicit_serial=None: "emu1")

    class MockAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=SAMPLE_DUMPSYS_NOTIF.encode("utf-8"), stderr=b"", code=0)

    assert run_notifications(["--json", "--pkg", "shell"], MockAdb()) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert len(parsed) == 1
    assert parsed[0]["title"] == "OTP Verification"

    assert run_notifications(["--pkg", "com.nonexistent"], MockAdb()) == 0
    assert "(no active notifications for com.nonexistent)" in capsys.readouterr().out

    with pytest.raises(LlmadbError) as exc:
        run_notifications(["--unknown"], MockAdb())
    assert exc.value.code == E_USAGE
    assert exc.value.exit_code == EXIT_USAGE


def test_settle_ui_preserves_early_ephemeral_toast(monkeypatch):
    from llmadb.commands.tap import settle_ui

    monkeypatch.setattr("llmadb.commands.tap.time.sleep", lambda _: None)
    monkeypatch.setattr(
        "llmadb.commands.tap.detect_active_toasts",
        lambda adb, serial=None: ['! toast "You are now 3 steps away from being a developer." (pkg=com.android.settings)'],
    )
    monkeypatch.setattr("llmadb.commands.tap.dump_hierarchy_bytes", lambda adb, serial=None: b"ERROR: could not get idle state.")
    monkeypatch.setattr("llmadb.commands.tap.get_next_snapshot_id", lambda serial: 99)
    monkeypatch.setattr("llmadb.commands.tap.save_snapshot", lambda serial, snap: None)
    monkeypatch.setattr("llmadb.commands.ui.detect_window_state", lambda adb, serial=None: ("com.android.settings", 1080, 2400, []))

    class DummyAdb:
        pass

    snap = settle_ui(DummyAdb(), serial="emu1")
    assert '! toast "You are now 3 steps away from being a developer." (pkg=com.android.settings)' in snap.warnings
