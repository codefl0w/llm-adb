"""Handlers for app lifecycle and intent commands: launch, stop, clear, and open."""

import re
import shlex
import sys
import time
from typing import List, Optional

from llmadb.adb import Adb
from llmadb.cache import mark_snapshot_dirty
from llmadb.commands.current import get_current_state
from llmadb.commands.info import extract_launcher_from_dumpsys
from llmadb.device import resolve_device
from llmadb.errors import (
    E_ADB,
    E_NOT_FOUND,
    E_USAGE,
    EXIT_ADB,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    LlmadbError,
)
from llmadb.output import emit_lines

COMPONENT_RE = re.compile(r"^([a-zA-Z0-9_.]+/[a-zA-Z0-9_.$]+)$")
URI_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+_.-]*:")


def resolve_launcher_component(adb: Adb, pkg: str, serial: str) -> Optional[str]:
    """Resolve launcher component for a package via cmd package or dumpsys fallback."""
    if "/" in pkg:
        return pkg

    # Primary: cmd package resolve-activity --brief
    res = adb.run(
        [
            "shell",
            "cmd",
            "package",
            "resolve-activity",
            "--brief",
            "-c",
            "android.intent.category.LAUNCHER",
            pkg,
        ],
        serial=serial,
        timeout=5.0,
    )
    for line in reversed(res.text.splitlines()):
        line = line.strip()
        m = COMPONENT_RE.match(line)
        if m and not line.startswith("priority="):
            return m.group(1)

    # Fallback: dumpsys package
    dump_res = adb.run(["shell", "dumpsys", "package", pkg], serial=serial, timeout=5.0)
    comp = extract_launcher_from_dumpsys(dump_res.text, pkg)
    if comp:
        return comp

    return None


def _parse_single_package_arg(args: List[str], cmd_name: str) -> str:
    """Validate and extract a single package positional argument."""
    pkg = ""
    for a in args:
        if a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown {cmd_name} option '{a}'",
                hint=f"usage: llmadb {cmd_name} <package>",
                exit_code=EXIT_USAGE,
            )
        if pkg:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint=f"usage: llmadb {cmd_name} <package>",
                exit_code=EXIT_USAGE,
            )
        pkg = a.strip()

    if not pkg:
        raise LlmadbError(
            code=E_USAGE,
            message="missing package name",
            hint=f"usage: llmadb {cmd_name} <package>",
            exit_code=EXIT_USAGE,
        )
    return pkg


def run_launch(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'launch [--stop] <pkg>': optionally force-stop, start app, and return current state."""
    stop_first = False
    pkg = ""

    for a in args:
        if a == "--stop":
            stop_first = True
        elif a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown launch option '{a}'",
                hint="usage: llmadb launch [--stop] <package>",
                exit_code=EXIT_USAGE,
            )
        elif pkg:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint="usage: llmadb launch [--stop] <package>",
                exit_code=EXIT_USAGE,
            )
        else:
            pkg = a.strip()

    if not pkg:
        raise LlmadbError(
            code=E_USAGE,
            message="missing package name",
            hint="usage: llmadb launch [--stop] <package>",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)

    if stop_first:
        base_pkg = pkg.split("/", 1)[0]
        adb.run(["shell", "am", "force-stop", base_pkg], serial=target_serial, timeout=5.0, check=True)
        time.sleep(0.15)

    component = resolve_launcher_component(adb, pkg, serial=target_serial)

    launched = False
    if component:
        start_res = adb.run(
            ["shell", f"am start -n {shlex.quote(component)}"],
            serial=target_serial,
            timeout=10.0,
        )
        out_combined = start_res.text + "\n" + start_res.stderr_text
        if start_res.code == 0 and "Error:" not in out_combined and "Exception" not in out_combined:
            launched = True

    if not launched:
        # Fallback: monkey launcher intent
        base_pkg = pkg.split("/", 1)[0]
        monkey_res = adb.run(
            [
                "shell",
                "monkey",
                "-p",
                base_pkg,
                "-c",
                "android.intent.category.LAUNCHER",
                "1",
            ],
            serial=target_serial,
            timeout=10.0,
        )
        monkey_out = monkey_res.text + "\n" + monkey_res.stderr_text
        if "No activities found" in monkey_out or monkey_res.code != 0:
            raise LlmadbError(
                code=E_NOT_FOUND,
                message=f"could not launch package '{pkg}'",
                hint="verify package is installed and has a LAUNCHER activity ('llmadb info <pkg>')",
                exit_code=EXIT_NOT_FOUND,
            )

    time.sleep(0.3)
    mark_snapshot_dirty(target_serial)
    state = get_current_state(adb, serial=target_serial)
    emit_lines([state], max_lines=max_lines)
    return 0


def run_open(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'open <url|uri> [--pkg P]': launch VIEW intent for URLs, App Links, or deep links."""
    uri = ""
    target_pkg: Optional[str] = None
    end_of_opts = False

    idx = 0
    while idx < len(args):
        a = args[idx]
        if not end_of_opts and a == "--":
            end_of_opts = True
            idx += 1
            continue
        if not end_of_opts and a == "--pkg":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --pkg requires package name", "specify --pkg <package>", EXIT_USAGE)
            target_pkg = args[idx + 1].strip()
            idx += 2
            continue
        if not end_of_opts and a.startswith("--pkg="):
            target_pkg = a.split("=", 1)[1].strip()
            idx += 1
            continue
        if not end_of_opts and a.startswith("-"):
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown open option '{a}'",
                hint="usage: llmadb open <url|uri> [--pkg P]",
                exit_code=EXIT_USAGE,
            )
        if not uri:
            uri = a.strip()
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unexpected extra argument '{a}'",
                hint="usage: llmadb open <url|uri> [--pkg P]",
                exit_code=EXIT_USAGE,
            )

    if not uri:
        raise LlmadbError(
            code=E_USAGE,
            message="missing URL or URI argument",
            hint="usage: llmadb open <url|uri> [--pkg P] (e.g. llmadb open https://example.com)",
            exit_code=EXIT_USAGE,
        )

    if not URI_SCHEME_RE.match(uri):
        raise LlmadbError(
            code=E_USAGE,
            message=f"invalid URI '{uri}': missing scheme",
            hint="include a URI scheme (e.g. https://example.com, myapp://callback, or tel:+15551234)",
            exit_code=EXIT_USAGE,
        )

    target_serial = resolve_device(adb, explicit_serial=serial)
    cmd = f"am start -a android.intent.action.VIEW -d {shlex.quote(uri)}"
    if target_pkg:
        cmd += f" -p {shlex.quote(target_pkg)}"

    res = adb.run(["shell", cmd], serial=target_serial, timeout=10.0)
    combined = f"{res.text}\n{res.stderr_text}"
    if (
        res.code != 0
        or "Error:" in combined
        or "unable to resolve Intent" in combined
        or "Exception" in combined
    ):
        err_line = next(
            (l.strip() for l in combined.splitlines() if "Error" in l or "Exception" in l or "unable to resolve" in l),
            combined.strip() or f"exit code {res.code}",
        )
        if "unable to resolve" in combined or "Activity not found" in combined or "does not exist" in combined:
            raise LlmadbError(
                code=E_NOT_FOUND,
                message=f"no activity found to open '{uri}': {err_line}",
                hint="verify URI scheme or target package with 'llmadb info <pkg>'",
                exit_code=EXIT_NOT_FOUND,
            )
        raise LlmadbError(
            code=E_ADB,
            message=f"failed to open '{uri}': {err_line}",
            hint="check URI syntax and target app availability",
            exit_code=EXIT_ADB,
        )

    time.sleep(0.3)
    mark_snapshot_dirty(target_serial)
    state = get_current_state(adb, serial=target_serial)
    emit_lines([state], max_lines=max_lines)
    return 0


def run_stop(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'stop <pkg>': force-stop application."""
    pkg = _parse_single_package_arg(args, "stop")

    target_serial = resolve_device(adb, explicit_serial=serial)
    adb.run(["shell", "am", "force-stop", pkg], serial=target_serial, timeout=5.0, check=True)
    sys.stdout.write(f"stopped {pkg}\n")
    sys.stdout.flush()
    return 0


def run_clear(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'clear <pkg>': clear application data and cache via pm clear."""
    pkg = _parse_single_package_arg(args, "clear")

    target_serial = resolve_device(adb, explicit_serial=serial)
    res = adb.run(["shell", "pm", "clear", pkg], serial=target_serial, timeout=10.0)
    out = res.text.strip()
    if "Success" not in out:
        raise LlmadbError(
            code=E_ADB,
            message=f"failed to clear package '{pkg}': {out or res.stderr_text.strip() or 'Failed'}",
            hint="check that package exists and is not protected",
            exit_code=EXIT_ADB,
        )

    sys.stdout.write(f"cleared {pkg}\n")
    sys.stdout.flush()
    return 0
