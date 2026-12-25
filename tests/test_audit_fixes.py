"""Regression tests for codebase audit fixes (CLI help, validation, diff, screen, swipe, log, hardware)."""

import io
import pytest
from PIL import Image, ImageDraw

from llmadb.adb import Result as AdbResult
from llmadb.annotate import draw_grid, get_default_font
from llmadb.cache import load_snapshot, save_snapshot
from llmadb.cli import OWNED_COMMANDS, main
from llmadb.commands.cache_cmd import run_clear_cache
from llmadb.commands.current import parse_component, run_current
from llmadb.commands.devices import run_devices
from llmadb.commands.hardware import parse_df
from llmadb.commands.info import run_info
from llmadb.commands.input import run_key, run_swipe, run_type
from llmadb.commands.launch import run_clear, run_launch, run_stop
from llmadb.commands.log import resolve_package_pids, run_log, run_mark
from llmadb.commands.screen import run_screen
from llmadb.commands.ui import run_ui
from llmadb.commands.waitfor import run_waitfor
from llmadb.errors import E_USAGE, EXIT_USAGE, LlmadbError
from llmadb.ocr import OcrBox
from llmadb.uitree import Element, Snapshot, format_snapshot_diff


def test_subcommand_help_works_for_all_owned_commands(capsys):
    for cmd in sorted(OWNED_COMMANDS):
        assert main([cmd, "--help"]) == 0
        out = capsys.readouterr().out
        assert f"Usage: llmadb {cmd}" in out

    assert main(["tap", "-h"]) == 0
    assert "Usage: llmadb tap" in capsys.readouterr().out

    assert main(["--help", "screen"]) == 0
    assert "Usage: llmadb screen" in capsys.readouterr().out


def test_type_double_dash_allows_literal_help_string(monkeypatch):
    captured = []
    monkeypatch.setattr("llmadb.cli.run_type", lambda args, adb, serial=None, max_lines=None: (captured.append(args), 0)[1])
    assert main(["type", "--", "--help"]) == 0
    assert captured == [["--", "--help"]]


def test_format_snapshot_diff_detects_flag_changes():
    el_off = Element(
        idx=1,
        node_type="switch",
        label="Wi-Fi",
        resource_id="",
        short_id="",
        bounds=(0, 100, 1080, 220),
        center=(540, 160),
        flags=[],
    )
    el_on = Element(
        idx=1,
        node_type="switch",
        label="Wi-Fi",
        resource_id="",
        short_id="",
        bounds=(0, 100, 1080, 220),
        center=(540, 160),
        flags=["checked"],
    )
    snap1 = Snapshot(id=1, screen_width=1080, screen_height=2400, app_package="app", rotation=0, elements=[el_off])
    snap2 = Snapshot(id=2, screen_width=1080, screen_height=2400, app_package="app", rotation=0, elements=[el_on])

    diff = format_snapshot_diff(snap1, snap2)
    assert "(no changes)" not in diff
    assert '- 1 switch "Wi-Fi" @540,160' in diff
    assert '+ 1 switch "Wi-Fi" [checked] @540,160' in diff


def test_swipe_queries_live_window_dimensions_when_no_snapshot(monkeypatch):
    monkeypatch.setattr("llmadb.commands.input.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.input.load_snapshot", lambda serial: None)
    monkeypatch.setattr("llmadb.commands.input.detect_window_state", lambda adb, serial=None: ("pkg", 720, 1280, []))

    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_swipe(["up", "--no-ui"], RecAdb()) == 0
    # Must use 720x1280 (cx=360, y1=960, y2=320), NOT hardcoded 1080x1920 (cx=540, y1=1440)
    assert calls[-1] == ["shell", "input", "swipe", "360", "960", "360", "320", "300"]


def test_type_supports_double_dash_prefix_and_strict_validation(monkeypatch):
    monkeypatch.setattr("llmadb.commands.input.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.input.load_snapshot", lambda serial: None)

    calls = []

    class RecAdb:
        def run(self, args, **kwargs):
            calls.append(args)
            return AdbResult(stdout=b"", stderr=b"", code=0)

    assert run_type(["--no-ui", "--", "-50%"], RecAdb()) == 0
    assert calls[-1] == ["shell", "input", "text", "-50%"]

    for bad in ([], ["--unknown", "hi"], ["hi", "--settle-timeout", "abc"], ["hello", "extra"]):
        with pytest.raises(LlmadbError) as exc:
            run_type(bad, RecAdb())
        assert exc.value.code == E_USAGE
        assert exc.value.exit_code == EXIT_USAGE


def test_strict_option_validation_across_commands():
    class FailAdb:
        def run(self, args, **kwargs):
            raise AssertionError("adb should not be called on usage error")

    invalid_calls = [
        (run_swipe, ["--unknown", "up"]),
        (run_swipe, ["up", "--dist", "notfloat"]),
        (run_swipe, ["up", "--dist", "-0.5"]),
        (run_swipe, ["up", "--dur", "abc"]),
        (run_swipe, ["100,200", "300"]),
        (run_swipe, ["100,abc", "300,400"]),
        (run_key, ["--unknown", "home"]),
        (run_key, ["home", "--settle-timeout", "bad"]),
        (run_waitfor, ["--unknown"]),
        (run_waitfor, ["--text", "OK", "--timeout", "bad"]),
        (run_waitfor, ["--text", "OK", "--timeout", "0"]),
        (run_waitfor, ["--text"]),
        (run_ui, ["--unknown"]),
        (run_current, ["--unknown"]),
        (run_info, ["--unknown", "com.example"]),
        (run_launch, ["--unknown", "com.example"]),
        (run_stop, ["--unknown", "com.example"]),
        (run_clear, ["--unknown", "com.example"]),
        (run_mark, ["--unknown"]),
        (run_log, ["-n", "-5"]),
        (run_screen, ["--unknown"]),
        (run_screen, ["--max-edge", "-1"]),
        (run_screen, ["--grid", "0"]),
        (run_screen, ["--element", "0"]),
    ]
    for fn, args in invalid_calls:
        with pytest.raises(LlmadbError) as exc:
            fn(args, FailAdb())
        assert exc.value.code == E_USAGE, f"{fn.__name__}({args}) expected E_USAGE"
        assert exc.value.exit_code == EXIT_USAGE

    with pytest.raises(LlmadbError) as exc:
        run_devices(["--unknown"], FailAdb())
    assert exc.value.code == E_USAGE


def test_waitfor_honors_max_lines(monkeypatch, capsys):
    monkeypatch.setattr("llmadb.commands.waitfor.resolve_device", lambda adb, explicit_serial=None: "emu1")
    snap = Snapshot(
        id=1,
        screen_width=1080,
        screen_height=2400,
        app_package="com.example",
        rotation=0,
        elements=[
            Element(idx=i, node_type="text", label=f"Item {i}", resource_id="", short_id="", bounds=(0, i * 100, 500, i * 100 + 50), center=(250, i * 100 + 25))
            for i in range(1, 8)
        ],
    )
    monkeypatch.setattr("llmadb.commands.waitfor.get_ui_snapshot", lambda adb, serial=None: snap)

    class DummyAdb:
        pass

    assert run_waitfor(["--text", "Item 3"], DummyAdb(), max_lines=3) == 0
    out = capsys.readouterr().out
    lines = out.strip().splitlines()
    assert len(lines) == 4
    assert "[truncated: 5 more lines]" in lines[-1]


def test_clear_cache_respects_env_serial(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("llmadb.cache.get_base_cache_dir", lambda: tmp_path)
    monkeypatch.setenv("LLMADB_SERIAL", "dev1")

    for dev in ("dev1", "dev2"):
        s = tmp_path / dev / "screens"
        s.mkdir(parents=True)
        (s / "1.png").write_bytes(b"a" * 100)

    class DummyAdb:
        pass

    assert run_clear_cache([], DummyAdb(), serial=None) == 0
    assert "cleared 1 files" in capsys.readouterr().out
    assert not (tmp_path / "dev1" / "screens" / "1.png").exists()
    assert (tmp_path / "dev2" / "screens" / "1.png").exists()


def test_screen_output_format_jpeg_and_no_ui_element_crop_and_landscape_ocr_rotation(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr("llmadb.commands.screen.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.ocr.is_ocr_available", lambda: True)
    monkeypatch.setattr(
        "llmadb.ocr.extract_ocr_boxes",
        lambda image, **kw: [OcrBox(text="Landscape Btn", bounds=(100, 100, 300, 160), confidence=0.95)],
    )

    # Save portrait snapshot with element #1
    save_snapshot(
        "emu1",
        Snapshot(
            id=5,
            screen_width=1080,
            screen_height=2400,
            app_package="com.example.app",
            rotation=0,
            elements=[
                Element(
                    idx=1,
                    node_type="button",
                    label="Target",
                    resource_id="",
                    short_id="",
                    bounds=(200, 400, 800, 700),
                    center=(500, 550),
                )
            ],
        ),
    )

    buf_p = io.BytesIO()
    Image.new("RGB", (1080, 2400), color=(40, 80, 120)).save(buf_p, format="PNG")
    png_portrait = buf_p.getvalue()

    class PortraitAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=png_portrait, stderr=b"", code=0)

    jpg_out = tmp_path / "crop.jpg"
    assert run_screen(["--no-ui", "--element", "1", "-o", str(jpg_out)], PortraitAdb()) == 0
    out_text = capsys.readouterr().out
    assert "region=200,400,800,700" in out_text
    assert jpg_out.exists()
    with Image.open(jpg_out) as saved_img:
        assert saved_img.format == "JPEG"
        assert saved_img.size == (600, 300)

    # Landscape --no-ui --ocr must store rotation=1
    buf_l = io.BytesIO()
    Image.new("RGB", (2400, 1080), color=(50, 50, 50)).save(buf_l, format="PNG")
    png_landscape = buf_l.getvalue()

    class LandscapeAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=png_landscape, stderr=b"", code=0)

    assert run_screen(["--no-ui", "--ocr"], LandscapeAdb()) == 0
    saved_l = load_snapshot("emu1")
    assert saved_l is not None
    assert saved_l.rotation == 1
    assert saved_l.screen_width == 2400
    assert saved_l.screen_height == 1080


def test_draw_grid_region_origin_labels_device_coords():
    img = Image.new("RGB", (400, 400), (20, 20, 20))
    draw = ImageDraw.Draw(img, "RGBA")
    recorded_labels = []
    orig_text = draw.text

    def spy_text(xy, text, *args, **kwargs):
        recorded_labels.append(str(text))
        return orig_text(xy, text, *args, **kwargs)

    draw.text = spy_text
    draw_grid(
        draw,
        width=400,
        height=400,
        interval_device_px=100,
        scale_x=1.0,
        scale_y=1.0,
        font=get_default_font(14),
        origin_x=300,
        origin_y=1000,
    )
    assert "400" in recorded_labels
    assert "1100" in recorded_labels
    assert "1200" in recorded_labels
    assert "400,1200" in recorded_labels
    assert "100" not in recorded_labels


def test_current_parse_component_supports_inner_class_dollar():
    focus = "  mCurrentFocus=Window{abc u0 com.example.app/com.example.app.MainActivity$InnerDialog}"
    assert parse_component(focus, "") == "com.example.app/com.example.app.MainActivity$InnerDialog"


def test_hardware_parse_df_wrapped_line():
    wrapped = """Filesystem           1K-blocks     Used Available Use% Mounted on
/dev/block/platform/soc/1d84000.ufshc/by-name/userdata
                     112345678 23456789  88888888  21% /data
"""
    st = parse_df(wrapped)
    assert st["data_size_gb"] == round(112345678 / (1024 * 1024), 1)
    assert st["data_used_gb"] == round(23456789 / (1024 * 1024), 1)


def test_log_resolve_package_pids_quotes_and_uses_ps_a_fallback():
    cmds = []

    class PsFallbackAdb:
        def run(self, args, **kwargs):
            cmds.append(args)
            if "pidof" in args[1]:
                return AdbResult(stdout=b"", stderr=b"", code=1)
            return AdbResult(stdout=b"u0_a123 4567 100 100000 50000 0 0 S com.example.app\n", stderr=b"", code=0)

    pids = resolve_package_pids(PsFallbackAdb(), "com.example.app", serial="emu1")
    assert pids == {"4567"}
    assert "ps -A 2>/dev/null || ps" in cmds[1][1]


def test_ui_raw_trims_trailing_uiautomator_noise_to_valid_xml(monkeypatch, capsys):
    import xml.etree.ElementTree as ET
    from llmadb.commands.ui import clean_raw_hierarchy_xml

    dirty = (
        b"warning: something\n"
        b"<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        b'<hierarchy rotation="0"><node text="OK" bounds="[0,0][100,100]" /></hierarchy>'
        b"UI hierchary dumped to: /dev/tty\n"
    )
    cleaned = clean_raw_hierarchy_xml(dirty)
    assert cleaned.startswith("<?xml")
    assert cleaned.endswith("</hierarchy>")
    assert "UI hierchary" not in cleaned
    root = ET.fromstring(cleaned)
    assert root.tag == "hierarchy"

    # Non-XML error output is preserved untouched for debugging
    assert clean_raw_hierarchy_xml(b"ERROR: could not get idle state.\n") == "ERROR: could not get idle state."

    monkeypatch.setattr("llmadb.commands.ui.resolve_device", lambda adb, explicit_serial=None: "emu1")
    monkeypatch.setattr("llmadb.commands.ui.dump_hierarchy_bytes", lambda adb, serial=None, compressed=False: dirty)

    class DummyAdb:
        pass

    assert run_ui(["--raw"], DummyAdb()) == 0
    out = capsys.readouterr().out.strip()
    assert ET.fromstring(out).tag == "hierarchy"


def test_broken_pipe_exits_cleanly_zero(monkeypatch):
    import errno
    import sys
    from llmadb.output import emit_lines, is_broken_pipe_error

    assert is_broken_pipe_error(BrokenPipeError(errno.EPIPE, "Broken pipe")) is True
    assert is_broken_pipe_error(OSError(errno.EPIPE, "Broken pipe")) is True
    assert is_broken_pipe_error(OSError(errno.ENOENT, "No such file")) is False

    class BrokenStdout:
        def write(self, _):
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")

        def flush(self):
            pass

    monkeypatch.setattr(sys, "stdout", BrokenStdout())
    # emit_lines swallows EPIPE without raising
    emit_lines(["line1", "line2"])
    # main() returns 0 cleanly on BrokenPipeError
    assert main(["--help-llm"]) == 0


def test_screen_native_and_max_edge_zero_preserve_full_resolution(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr("llmadb.commands.screen.resolve_device", lambda adb, explicit_serial=None: "emu1")

    buf = io.BytesIO()
    Image.new("RGB", (1080, 2400), color=(30, 60, 90)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    class MockAdb:
        def run(self, args, **kwargs):
            return AdbResult(stdout=png_bytes, stderr=b"", code=0)

    out_native = tmp_path / "native.png"
    assert run_screen(["--raw", "--no-ui", "--native", "-o", str(out_native)], MockAdb()) == 0
    line = capsys.readouterr().out
    assert "size=1080x2400" in line and "scale=1.0" in line
    with Image.open(out_native) as im:
        assert im.size == (1080, 2400)

    out_zero = tmp_path / "zero.png"
    assert run_screen(["--raw", "--no-ui", "--max-edge", "0", "-o", str(out_zero)], MockAdb()) == 0
    with Image.open(out_zero) as im:
        assert im.size == (1080, 2400)

    # Conflicting --native + positive --max-edge raises E_USAGE
    with pytest.raises(LlmadbError) as exc:
        run_screen(["--native", "--max-edge", "960"], MockAdb())
    assert exc.value.code == E_USAGE
    assert exc.value.exit_code == EXIT_USAGE
