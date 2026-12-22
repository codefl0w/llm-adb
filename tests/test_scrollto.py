"""Tests for 'scroll-to' command: matching, swiping, early end-of-list stop, and validation."""

import pytest

from llmadb.adb import Result as AdbResult
from llmadb.commands.scrollto import match_snapshot_target, run_scroll_to
from llmadb.errors import E_NOT_FOUND, E_USAGE, EXIT_NOT_FOUND, EXIT_USAGE, LlmadbError
from llmadb.uitree import Element, Snapshot


def _make_snap(snap_id: int, items: list, raw_xml: bytes = b"") -> Snapshot:
    elements = [
        Element(
            idx=i + 1,
            node_type="text",
            label=label,
            resource_id=rid,
            short_id=rid.split(":id/")[-1] if ":id/" in rid else rid,
            bounds=(0, 200 + i * 150, 1080, 320 + i * 150),
            center=(540, 260 + i * 150),
        )
        for i, (label, rid) in enumerate(items)
    ]
    return Snapshot(
        id=snap_id,
        screen_width=1080,
        screen_height=2400,
        app_package="com.example.app",
        rotation=0,
        elements=elements,
        raw_xml=raw_xml,
    )


def test_match_snapshot_target_text_and_id():
    snap = _make_snap(1, [("Network & internet", "com.example.app:id/net_row"), ("Build number", "build_id")])
    assert match_snapshot_target(snap, text_target="Build number").idx == 2
    assert match_snapshot_target(snap, text_target="network").idx == 1
    assert match_snapshot_target(snap, id_target="net_row").idx == 1
    assert match_snapshot_target(snap, id_target="build_id").idx == 2
    assert match_snapshot_target(snap, text_target="Missing") is None


def test_scroll_to_already_visible_zero_swipes(monkeypatch, capsys):
    snap = _make_snap(1, [("Target Row", "row_1")], raw_xml=b"<h>1</h>")
    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", lambda adb, serial=None: snap)

    class NoSwipeAdb:
        def run(self, args, **kwargs):
            raise AssertionError("should not swipe when target is already on screen")

    assert run_scroll_to(["--text", "Target Row"], NoSwipeAdb()) == 0
    out = capsys.readouterr().out
    assert '1 text "Target Row"' in out


def test_scroll_to_finds_target_after_swipes(monkeypatch, capsys):
    snaps = [
        _make_snap(1, [("Item 1", "i1"), ("Item 2", "i2")], raw_xml=b"<h>page1</h>"),
        _make_snap(2, [("Item 3", "i3"), ("Item 4", "i4")], raw_xml=b"<h>page2</h>"),
        _make_snap(3, [("Item 5", "i5"), ("List Item #28", "item_28")], raw_xml=b"<h>page3</h>"),
    ]
    idx = {"i": 0}

    def fake_get_snap(adb, serial=None):
        s = snaps[idx["i"]]
        idx["i"] += 1
        return s

    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", fake_get_snap)
    monkeypatch.setattr("llmadb.commands.scrollto.time.sleep", lambda _: None)

    swipes = []

    class RecAdb:
        def run(self, args, **kwargs):
            swipes.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_scroll_to(["--id", "item_28", "--dir", "up", "--max-swipes", "5"], RecAdb()) == 0
    assert len(swipes) == 2
    assert swipes[0][:4] == ["shell", "input", "swipe", "540"]
    out = capsys.readouterr().out
    assert 'List Item #28' in out


def test_scroll_to_stops_early_on_matching_content_hash(monkeypatch):
    same_snap = _make_snap(1, [("Bottom Item", "bot")], raw_xml=b"<h>same-end</h>")
    same_snap_2 = _make_snap(2, [("Bottom Item", "bot")], raw_xml=b"<h>same-end</h>")
    snaps = [same_snap, same_snap_2]
    idx = {"i": 0}

    def fake_get_snap(adb, serial=None):
        s = snaps[min(idx["i"], len(snaps) - 1)]
        idx["i"] += 1
        return s

    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", fake_get_snap)
    monkeypatch.setattr("llmadb.commands.scrollto.time.sleep", lambda _: None)

    swipes = []

    class RecAdb:
        def run(self, args, **kwargs):
            swipes.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    with pytest.raises(LlmadbError) as exc:
        run_scroll_to(["--text", "Never Exists", "--max-swipes", "8"], RecAdb())
    assert exc.value.code == E_NOT_FOUND
    assert exc.value.exit_code == EXIT_NOT_FOUND
    assert "reached end of list after 1 swipe(s)" in exc.value.message
    assert "--dir down" in exc.value.hint
    assert len(swipes) == 1


def test_scroll_to_does_not_false_stop_on_busy_empty_dumps(monkeypatch, capsys):
    busy1 = Snapshot(id=1, screen_width=1080, screen_height=2400, app_package="app", rotation=0, elements=[], raw_xml=b"ERROR: could not get idle state.")
    busy2 = Snapshot(id=2, screen_width=1080, screen_height=2400, app_package="app", rotation=0, elements=[], raw_xml=b"ERROR: could not get idle state.")
    settled = _make_snap(3, [("Build number", "build_num")], raw_xml=b"<h>settled</h>")
    snaps = [busy1, busy2, settled]
    idx = {"i": 0}

    def fake_get_snap(adb, serial=None):
        s = snaps[idx["i"]]
        idx["i"] += 1
        return s

    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", fake_get_snap)
    monkeypatch.setattr("llmadb.commands.scrollto.time.sleep", lambda _: None)

    class RecAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_scroll_to(["--text", "Build number", "--max-swipes", "4"], RecAdb()) == 0
    assert "Build number" in capsys.readouterr().out


def test_scroll_to_aborts_early_on_perpetually_busy_screen(monkeypatch):
    busy = Snapshot(id=1, screen_width=1080, screen_height=2400, app_package="app", rotation=0, elements=[], raw_xml=b"ERROR: could not get idle state.")
    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", lambda adb, serial=None: busy)
    monkeypatch.setattr("llmadb.commands.scrollto.time.sleep", lambda _: None)

    swipes = []

    class RecAdb:
        def run(self, args, **kwargs):
            swipes.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    with pytest.raises(LlmadbError) as exc:
        run_scroll_to(["--text", "Build number", "--max-swipes", "8"], RecAdb())
    assert exc.value.code == E_NOT_FOUND
    assert "busy/animating" in exc.value.message
    assert "screen --ocr" in exc.value.hint
    assert len(swipes) == 2


def test_scroll_to_exhausts_max_swipes(monkeypatch):
    counter = {"n": 0}

    def fake_get_snap(adb, serial=None):
        counter["n"] += 1
        n = counter["n"]
        return _make_snap(n, [(f"Item {n}", f"id_{n}")], raw_xml=f"<h>{n}</h>".encode())

    monkeypatch.setattr("llmadb.commands.scrollto.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.scrollto.get_ui_snapshot", fake_get_snap)
    monkeypatch.setattr("llmadb.commands.scrollto.time.sleep", lambda _: None)

    swipes = []

    class RecAdb:
        def run(self, args, **kwargs):
            swipes.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    with pytest.raises(LlmadbError) as exc:
        run_scroll_to(["--text", "Not There", "--dir", "left", "--max-swipes", "3"], RecAdb())
    assert exc.value.code == E_NOT_FOUND
    assert exc.value.exit_code == EXIT_NOT_FOUND
    assert "after 3 swipe(s)" in exc.value.message
    assert "--dir right" in exc.value.hint
    assert len(swipes) == 3


def test_scroll_to_strict_validation():
    class FailAdb:
        def run(self, args, **kwargs):
            raise AssertionError("adb should not be called on usage error")

    invalid = [
        [],
        ["--text", "A", "--id", "B"],
        ["--text", "A", "--dir", "diagonal"],
        ["--text", "A", "--max-swipes", "0"],
        ["--text", "A", "--max-swipes", "abc"],
        ["--text", "A", "--dist", "-0.5"],
        ["--text", "A", "--dur", "0"],
        ["--text"],
        ["--unknown"],
    ]
    for args in invalid:
        with pytest.raises(LlmadbError) as exc:
            run_scroll_to(args, FailAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE
