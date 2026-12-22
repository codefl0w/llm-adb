"""Handler for 'notifications' command: inspect active Android notifications."""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from llmadb.adb import Adb
from llmadb.device import resolve_device
from llmadb.errors import E_USAGE, EXIT_USAGE, LlmadbError
from llmadb.output import emit_lines, emit_text
from llmadb.uitree import BIDI_CHARS

RECORD_HEADER_RE = re.compile(
    r"^\s*NotificationRecord\([0-9a-fx]+:\s*pkg=([^\s]+).*?\bid=(-?\d+)\s+tag=([^\s]+).*?\bkey=([^\s:]+)"
)
FLAGS_INLINE_RE = re.compile(r"\bflags=([^\s)]+)")
CATEGORY_INLINE_RE = re.compile(r"\bcategory=([^\s)]+)")
WHEN_RE = re.compile(r"^\s*when=(\d+)")
TICKER_RE = re.compile(r"^\s*tickerText=(.+)$")
ACTION_RE = re.compile(r'^\s*\[\d+\]\s+"([^"]+)"\s+->')
EXTRA_VALUE_RE = re.compile(r"^\s*(android\.[a-zA-Z0-9_.]+)=\S+\s+\((.*)\)\s*$")
EXTRA_LINES_RE = re.compile(r"^\s*android\.textLines=.*?\(\[(.*)\]\)\s*$")

SECTION_STOP_PREFIXES = (
    "Notification History:",
    "Notification Listeners:",
    "Notification Assistants:",
    "Ranking Config:",
    "Zen Mode:",
    "Historical Notifications:",
    "Snoozed notifications:",
)

MAX_BODY_CHARS = 240


@dataclass
class NotificationItem:
    pkg: str
    id: int
    tag: str
    key: str
    title: str = ""
    text: str = ""
    big_text: str = ""
    sub_text: str = ""
    ticker: str = ""
    category: str = ""
    ongoing: bool = False
    post_time_ms: int = 0
    actions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pkg": self.pkg,
            "id": self.id,
            "tag": self.tag,
            "key": self.key,
            "title": self.title,
            "text": self.text,
            "big_text": self.big_text,
            "sub_text": self.sub_text,
            "ticker": self.ticker,
            "category": self.category,
            "ongoing": self.ongoing,
            "post_time_ms": self.post_time_ms,
            "actions": list(self.actions),
        }


def _clean_text(raw: str) -> str:
    cleaned = raw.translate(BIDI_CHARS)
    return " ".join(cleaned.split())


def _extract_notification_list_lines(dumpsys_text: str) -> List[str]:
    """Slice active Notification List section from full dumpsys notification output."""
    lines = dumpsys_text.splitlines()
    start_idx: Optional[int] = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Notification List:"):
            start_idx = i + 1
            break

    if start_idx is None:
        # Fallback if caller passed pre-sliced NotificationRecord lines directly
        if any("NotificationRecord(" in l for l in lines):
            return lines
        return []

    section: List[str] = []
    for line in lines[start_idx:]:
        stripped = line.strip()
        if any(stripped.startswith(prefix) for prefix in SECTION_STOP_PREFIXES):
            break
        # Another top-level 2-space section heading (e.g. "  Group Helper:") terminates Notification List
        if line.startswith("  ") and not line.startswith("    ") and stripped.endswith(":"):
            break
        section.append(line)
    return section


def parse_notifications(dumpsys_text: str) -> List[NotificationItem]:
    """Parse active NotificationRecord entries from dumpsys notification output."""
    section_lines = _extract_notification_list_lines(dumpsys_text)
    if not section_lines:
        return []

    items: List[NotificationItem] = []
    current: Optional[NotificationItem] = None
    in_public_block = False
    in_extras = False
    in_actions = False
    extras_indent = 0
    actions_indent = 0

    for line in section_lines:
        m_hdr = RECORD_HEADER_RE.match(line)
        if m_hdr:
            pkg = m_hdr.group(1)
            nid = int(m_hdr.group(2))
            tag = "" if m_hdr.group(3) == "null" else m_hdr.group(3)
            key = m_hdr.group(4)

            flags_m = FLAGS_INLINE_RE.search(line)
            flags_str = flags_m.group(1) if flags_m else ""
            ongoing = ("ONGOING_EVENT" in flags_str) or ("FOREGROUND_SERVICE" in flags_str)

            cat_m = CATEGORY_INLINE_RE.search(line)
            category = ""
            if cat_m and cat_m.group(1) != "null":
                category = cat_m.group(1)

            current = NotificationItem(
                pkg=pkg,
                id=nid,
                tag=tag,
                key=key,
                category=category,
                ongoing=ongoing,
            )
            items.append(current)
            in_public_block = False
            in_extras = False
            in_actions = False
            continue

        if current is None:
            continue

        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))

        if stripped.startswith("publicNotification="):
            in_public_block = True
            in_extras = False
            in_actions = False
            continue

        if stripped.startswith("stats=") or stripped.startswith("mContactAffinity="):
            in_public_block = False
            in_extras = False
            in_actions = False
            continue

        if in_public_block:
            continue

        if in_extras:
            if stripped == "}" or (stripped and indent <= extras_indent):
                in_extras = False
            else:
                m_lines = EXTRA_LINES_RE.match(line)
                if m_lines and not current.big_text:
                    joined = _clean_text(m_lines.group(1))
                    if joined:
                        current.big_text = joined
                    continue

                m_ex = EXTRA_VALUE_RE.match(line)
                if m_ex:
                    k, v = m_ex.group(1), _clean_text(m_ex.group(2))
                    if not v or v == "null":
                        continue
                    if k == "android.title" and not current.title:
                        current.title = v
                    elif k == "android.conversationTitle" and not current.title:
                        current.title = v
                    elif k == "android.text" and not current.text:
                        current.text = v
                    elif k == "android.bigText" and not current.big_text:
                        current.big_text = v
                    elif k == "android.subText" and not current.sub_text:
                        current.sub_text = v
                continue

        if in_actions:
            if stripped == "}" or (stripped and indent <= actions_indent):
                in_actions = False
            else:
                m_act = ACTION_RE.match(line)
                if m_act:
                    act_label = _clean_text(m_act.group(1))
                    if act_label and act_label not in current.actions:
                        current.actions.append(act_label)
                continue

        if stripped.startswith("flags="):
            if "ONGOING_EVENT" in stripped or "FOREGROUND_SERVICE" in stripped:
                current.ongoing = True
        elif stripped.startswith("extras={"):
            in_extras = True
            extras_indent = indent
        elif stripped.startswith("actions={"):
            in_actions = True
            actions_indent = indent
        elif current.post_time_ms == 0 and stripped.startswith("when="):
            m_when = WHEN_RE.match(line)
            if m_when:
                current.post_time_ms = int(m_when.group(1))
        elif not current.ticker and stripped.startswith("tickerText="):
            m_tick = TICKER_RE.match(line)
            if m_tick:
                val = _clean_text(m_tick.group(1))
                if val and val != "null":
                    current.ticker = val

    return items


def query_notifications(
    adb: Adb,
    serial: Optional[str] = None,
    pkg_filter: Optional[str] = None,
) -> List[NotificationItem]:
    """Query active notifications via dumpsys notification --noredact with legacy fallback."""
    res = adb.run(["shell", "dumpsys", "notification", "--noredact"], serial=serial, timeout=8.0)
    raw = res.text

    # Android 7 (API 24) treats unknown arg '--noredact' as a package filter and omits Notification List
    if "Notification List:" not in raw and "NotificationRecord(" not in raw:
        res_legacy = adb.run(["shell", "dumpsys", "notification"], serial=serial, timeout=8.0)
        raw = res_legacy.text

    items = parse_notifications(raw)
    if pkg_filter:
        q = pkg_filter.lower()
        items = [it for it in items if q in it.pkg.lower()]
    return items


def format_notification_line(idx: int, item: NotificationItem, full: bool = False) -> str:
    """Format a single notification into a compact LLM-friendly line."""
    # Prefer big_text when it adds detail beyond text; fallback to ticker if body is empty
    body = item.text
    if item.big_text:
        if not body or len(item.big_text) >= len(body):
            body = item.big_text
    if not body and item.ticker:
        body = item.ticker

    if not full and len(body) > MAX_BODY_CHARS:
        body = body[: MAX_BODY_CHARS - 3] + "..."

    title = item.title
    if not full and len(title) > 120:
        title = title[:117] + "..."

    parts: List[str] = [f"{idx} [{item.pkg}]"]
    if title:
        esc_title = title.replace('"', '\\"')
        parts.append(f'"{esc_title}"')
    if body:
        esc_body = body.replace('"', '\\"')
        if title:
            parts.append("-")
        parts.append(f'"{esc_body}"')
    if not title and not body:
        parts.append("(no text)")

    tags: List[str] = []
    if item.sub_text:
        tags.append(f"sub={item.sub_text}")
    if item.ongoing:
        tags.append("ongoing")
    if item.actions:
        tags.append(f"actions={','.join(item.actions)}")
    if tags:
        parts.append(f"[{' '.join(tags)}]")

    return " ".join(parts)


def run_notifications(
    args: List[str],
    adb: Adb,
    serial: Optional[str] = None,
    max_lines: Optional[int] = None,
) -> int:
    """Handle 'notifications' command."""
    pkg_filter: Optional[str] = None
    json_mode = False
    full_mode = False

    idx = 0
    while idx < len(args):
        a = args[idx]
        if a == "--pkg":
            if idx + 1 >= len(args):
                raise LlmadbError(E_USAGE, "option --pkg requires package name", "specify --pkg <package>", EXIT_USAGE)
            pkg_filter = args[idx + 1]
            idx += 2
        elif a.startswith("--pkg="):
            pkg_filter = a.split("=", 1)[1]
            idx += 1
        elif a == "--json":
            json_mode = True
            idx += 1
        elif a == "--full":
            full_mode = True
            idx += 1
        else:
            raise LlmadbError(
                code=E_USAGE,
                message=f"unknown notifications option '{a}'",
                hint="usage: llmadb notifications [--pkg P] [--json] [--full]",
                exit_code=EXIT_USAGE,
            )

    target_serial = resolve_device(adb, explicit_serial=serial)
    items = query_notifications(adb, serial=target_serial, pkg_filter=pkg_filter)

    if json_mode:
        emit_text(json.dumps([it.to_dict() for it in items], indent=2, ensure_ascii=False), max_lines=max_lines)
        return 0

    if not items:
        msg = f"(no active notifications for {pkg_filter})" if pkg_filter else "(no active notifications)"
        emit_lines([msg], max_lines=max_lines)
        return 0

    lines = [format_notification_line(i, it, full=full_mode) for i, it in enumerate(items, start=1)]
    emit_lines(lines, max_lines=max_lines)
    return 0
