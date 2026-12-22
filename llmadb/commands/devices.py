"""Handler for 'devices' command."""

from typing import List, Optional

from llmadb.adb import Adb
from llmadb.device import list_devices
from llmadb.errors import E_NO_DEVICE, E_USAGE, EXIT_DEVICE_SELECTION, EXIT_USAGE, LlmadbError
from llmadb.output import emit_lines


def run_devices(
    args: List[str],
    adb: Adb,
    max_lines: Optional[int] = None,
) -> int:
    """List connected devices in TSV format."""
    if args:
        raise LlmadbError(
            code=E_USAGE,
            message=f"unknown devices option '{args[0]}'",
            hint="usage: llmadb devices",
            exit_code=EXIT_USAGE,
        )

    devices = list_devices(adb)
    if not devices:
        raise LlmadbError(
            code=E_NO_DEVICE,
            message="no devices",
            hint="check USB, enable USB debugging",
            exit_code=EXIT_DEVICE_SELECTION,
        )

    lines = [dev.to_tsv() for dev in devices]
    emit_lines(lines, max_lines=max_lines)
    return 0

