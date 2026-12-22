"""Tests for 'slide' command: percentage parsing, track math, target resolution, and validation."""

import pytest

from llmadb.adb import Result as AdbResult
from llmadb.commands.slide import (
    compute_slide_coords,
    parse_percentage,
    resolve_slide_element,
    run_slide,
)
from llmadb.errors import E_NOT_FOUND, E_USAGE, EXIT_NOT_FOUND, EXIT_USAGE, LlmadbError
from llmadb.uitree import Element, Snapshot


def _make_slider_snap() -> Snapshot:
    return Snapshot(
        id=10,
        screen_width=1080,
        screen_height=2400,
        app_package="com.example.app",
        rotation=0,
        elements=[
            Element(
                idx=1,
                node_type="text",
                label="Media volume",
                resource_id="",
                short_id="",
                bounds=(50, 400, 500, 460),
                center=(275, 430),
            ),
            Element(
                idx=2,
                node_type="slider",
                label="40%",
                resource_id="com.example.app:id/vol_slider",
                short_id="vol_slider",
                bounds=(100, 500, 1000, 600),
                center=(550, 550),
            ),
            Element(
                idx=3,
                node_type="slider",
                label="Vertical",
                resource_id="",
                short_id="vert_slider",
                bounds=(900, 300, 980, 1100),
                center=(940, 700),
            ),
        ],
    )


def test_parse_percentage():
    assert parse_percentage("0%") == 0.0
    assert parse_percentage("75%") == 75.0
    assert parse_percentage("100") == 100.0
    assert parse_percentage("50.5%") == 50.5

    for bad in ("-1%", "101", "abc", "", "%"):
        with pytest.raises(LlmadbError) as exc:
            parse_percentage(bad)
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE


def test_compute_slide_coords_horizontal_and_vertical():
    snap = _make_slider_snap()
    horiz = snap.elements[1]  # bounds=(100, 500, 1000, 600), label="40%"
    sx, sy, tx, ty = compute_slide_coords(horiz, 80.0)
    assert sy == 550 and ty == 550
    assert 100 < sx < tx < 1000
    # 0% and 100% stay inside padded track bounds
    _, _, tx0, _ = compute_slide_coords(horiz, 0.0)
    _, _, tx100, _ = compute_slide_coords(horiz, 100.0)
    assert tx0 > 100 and tx100 < 1000 and tx0 < tx100

    vert = snap.elements[2]  # bounds=(900, 300, 980, 1100)
    vx1, vy1, vx2, vy2 = compute_slide_coords(vert, 100.0)
    assert vx1 == 940 and vx2 == 940
    assert vy2 < vy1  # 100% is near top (smaller y)


def test_resolve_slide_element_by_index_id_and_text():
    snap = _make_slider_snap()
    assert resolve_slide_element("2", None, None, snap, 10).idx == 2
    assert resolve_slide_element("@2", None, None, snap, None).idx == 2
    assert resolve_slide_element("", None, "vol_slider", snap, None).idx == 2
    assert resolve_slide_element("", "40%", None, snap, None).idx == 2

    with pytest.raises(LlmadbError) as exc:
        resolve_slide_element("2", None, None, snap, 999)
    assert exc.value.code == E_NOT_FOUND
    assert exc.value.exit_code == EXIT_NOT_FOUND


def test_resolve_adjacent_slider_and_flutter_square_thumb():
    from llmadb.uitree import parse_ui_tree

    # 1. Android 17 Settings slider_frame leaf extracted as 'slider' and matched via label above it
    xml = b"""<hierarchy rotation="0">
      <node index="0" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]" visible-to-user="true">
        <node index="0" class="android.widget.TextView" text="Media volume" resource-id="android:id/title" bounds="[84,486][346,543]" visible-to-user="true" />
        <node index="1" class="android.widget.LinearLayout" resource-id="com.android.settings:id/slider_frame" bounds="[84,543][870,669]" visible-to-user="true" />
      </node>
    </hierarchy>"""
    parsed = parse_ui_tree(xml, snapshot_id=1)
    assert len(parsed.elements) == 2
    assert parsed.elements[1].node_type == "slider"
    assert parsed.elements[1].short_id == "com.android.settings:id/slider_frame" or parsed.elements[1].short_id == "slider_frame"

    resolved = resolve_slide_element("", "Media volume", None, parsed, None)
    assert resolved.node_type == "slider"
    assert resolved.bounds == (84, 543, 870, 669)

    # 2. Flutter Material 3 square-thumb SeekBar inside wider Row container
    flutter_snap = Snapshot(
        id=2,
        screen_width=1080,
        screen_height=2400,
        app_package="com.example.flutter",
        rotation=0,
        elements=[
            Element(idx=20, node_type="view", label="Slider: 40", resource_id="", short_id="", bounds=(32, 1533, 1049, 1659), center=(540, 1596)),
            Element(idx=21, node_type="slider", label="40%", resource_id="", short_id="", bounds=(483, 1533, 609, 1659), center=(546, 1596)),
        ],
    )
    sx, sy, tx80, ty80 = compute_slide_coords(flutter_snap.elements[1], 80.0, snapshot=flutter_snap)
    assert sx == 546 and sy == 1596 and ty80 == 1596
    assert 800 <= tx80 <= 900  # Full-track 80%, not confined to 126px thumb!

    _, _, tx0, _ = compute_slide_coords(flutter_snap.elements[1], 0.0, snapshot=flutter_snap)
    _, _, tx100, _ = compute_slide_coords(flutter_snap.elements[1], 100.0, snapshot=flutter_snap)
    assert tx0 < 350
    assert tx100 >= 950


def test_run_slide_swipe_and_tap_same_pos(monkeypatch, capsys):
    snap = _make_slider_snap()
    monkeypatch.setattr("llmadb.commands.slide.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.slide.load_snapshot", lambda serial: snap)

    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_slide(["2", "80%", "--dur", "400", "--no-ui"], RecAdb()) == 0
    assert calls[-1][:3] == ["shell", "input", "swipe"]
    assert calls[-1][-1] == "400"
    assert "slid #2 to 80%" in capsys.readouterr().out

    # Target matches current 40% -> uses input tap
    calls.clear()
    assert run_slide(["--id", "vol_slider", "40%", "--no-ui"], RecAdb()) == 0
    assert calls[-1][:3] == ["shell", "input", "tap"]


def test_run_slide_validation():
    class FailAdb:
        def run(self, args, **kwargs):
            raise AssertionError("adb should not be called on usage error")

    invalid = [
        [],
        ["2"],
        ["2", "50%", "extra"],
        ["--id", "vol_slider"],
        ["--text", "a", "--id", "b", "50%"],
        ["2", "150%"],
        ["2", "50%", "--dur", "0"],
        ["2", "50%", "--snap", "bad"],
        ["2", "50%", "--unknown"],
    ]
    for args in invalid:
        with pytest.raises(LlmadbError) as exc:
            run_slide(args, FailAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE
