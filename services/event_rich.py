"""Presentation helpers shared by Telegram's Events and Universe menus."""

from datetime import datetime
from html import escape
import re
from zoneinfo import ZoneInfo

from services import rich_message as R
from services.rich_message_html import inline


def title(value):
    return R.heading(value, 2)


def label(value, detail):
    return R.paragraph([R.bold(value), " · ", str(detail)])


def name(value, limit=46):
    text = str(value or "—")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def date(value, zone="UTC"):
    if not value:
        return "—"
    try:
        stamp = datetime.fromisoformat(value).astimezone(ZoneInfo(zone))
    except (ValueError, TypeError, KeyError):
        return str(value)
    return stamp.strftime("%d %b %H:%M %Z")


def bar(value, width=8):
    filled = min(width, max(0, int(float(value or 0) * width)))
    return R.code("█" * filled + "░" * (width - filled))


def grid(headings, rows, *, caption=None):
    return R.table([[R.cell(str(key), header=True) for key in headings],
                    *[[R.cell("—" if value is None else value if isinstance(value, (dict, str, list)) else str(value))
                       for value in row] for row in rows]],
                   compact=True, striped=True, caption=caption)


def photo(url):
    return {"type": "photo", "photo": {"type": "photo", "media": url}}


def assets(bundle, items=()):
    labels = {"coins": "coins", "gems": "gems", "quest_points": "Quest Points"}
    entries = [f"{amount:,} {labels.get(key, key)}" for key, amount in (bundle or {}).items() if amount]
    entries.extend(name(item, 64) for item in items)
    return ", ".join(entries) or "—"


def panel(blocks, rows):
    return compatibility_html(blocks), rows, blocks


def compatibility_html(blocks):
    """Format the same tree with the tags accepted by classic Telegram messages."""
    lines = []
    for block in blocks or ():
        kind = block["type"]
        if kind in ("paragraph", "footer"):
            lines.append(inline(block["text"]))
        elif kind == "heading":
            lines.append(f'<b>{inline(block["text"])}</b>')
        elif kind == "divider":
            lines.append("")
        elif kind == "table":
            if block.get("caption"):
                lines.append(f'<b>{inline(block["caption"])}</b>')
            for index, row in enumerate(block["cells"]):
                text = " · ".join(inline(cell.get("text", "—")) for cell in row)
                lines.append(f"<b>{text}</b>" if index == 0 else text)
        elif kind == "details":
            # The plaintext twin preserves detail while keeping the summary first.
            summary = inline(block["summary"])
            detail = compatibility_html(block["blocks"])
            lines.append(f"<b>{summary}</b>\n{detail}" if detail else f"<b>{summary}</b>")
        elif kind == "photo":
            url = block["photo"]["media"]
            lines.append(f'<a href="{escape(url, quote=True)}">View image</a>')
    return "\n".join(lines).strip()


def from_html(text):
    """Convert existing format-specific HTML while retaining classic fallback."""
    from services.rich_layout import lines_from_html
    blocks = []
    for index, segment in enumerate(re.split(r"(?is)<blockquote(?:\s+expandable)?>(.*?)</blockquote>", text or "")):
        lines = [line for line in lines_from_html(segment) if line]
        if not lines:
            continue
        if index % 2:
            blocks.append(R.details("Scorecard and commentary", [R.paragraph(line) for line in lines]))
        elif blocks:
            blocks.extend(R.paragraph(line) for line in lines)
        else:
            blocks.extend([R.heading(lines[0]), *(R.paragraph(line) for line in lines[1:])])
    return blocks
