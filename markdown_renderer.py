"""Lightweight Markdown → HTML converter for QTextBrowser.

Qt's QTextBrowser supports a *subset* of HTML 4 / CSS 2.1, so all
generated markup is kept deliberately simple: inline styles only,
no CSS classes, no flexbox/grid, no ``<div>`` nesting tricks.

Supported Markdown elements
───────────────────────────
  • Headings  (# … ######)
  • Bold (**text** / __text__), italic (*text* / _text_)
  • Bold-italic (***text***)
  • Inline code (`code`) and fenced code blocks (``` … ```)
  • Unordered (- / * / +) and ordered (1.) lists
  • Task lists (- [x] / - [ ])
  • Tables  (| col | col |  with  |---|---|)
  • Links  [text](url)
  • Images  ![alt](url)
  • Block-quotes  (> text), including nested (>> text)
  • Horizontal rules  (--- / *** / ___)
  • Strikethrough  (~~text~~)
  • Superscript (^text^) and subscript (~text~)
  • Line breaks (trailing double-space or explicit <br>)
"""

from __future__ import annotations

import html as _html
import re

# ── Colour palette (Material-inspired) ───────────────────────────────
_CLR_CODE_BG = "#263238"
_CLR_CODE_FG = "#eeffff"
_CLR_INLINE_BG = "#e0e4ea"
_CLR_INLINE_FG = "#37474f"
_CLR_LINK = "#42a5f5"
_CLR_QUOTE_BORDER = "#90a4ae"
_CLR_QUOTE_TEXT = "#607d8b"
_CLR_TABLE_BORDER = "#bdbdbd"
_CLR_TABLE_HEADER_BG = "#e8eaf6"
_CLR_TABLE_STRIPE_BG = "#f5f5f5"
_CLR_CHECKBOX = "#43a047"

# ── Heading size map ─────────────────────────────────────────────────
_H_SIZES = {1: "17px", 2: "15px", 3: "14px", 4: "13px", 5: "12px", 6: "11px"}

# ── Sentinel characters for placeholder delimiters ───────────────────
_S = "\x00"
_E = "\x01"


# =====================================================================
# Public API
# =====================================================================


def markdown_to_html(text: str) -> str:
    """Convert a Markdown string to HTML suitable for QTextBrowser."""
    if not text:
        return ""

    _stash: dict[str, str] = {}
    _n = 0

    # ── 1. Stash fenced code blocks ──────────────────────────────────

    def _stash_fenced(m: re.Match) -> str:
        nonlocal _n
        code = _html.escape(m.group(2).rstrip("\n"))
        key = f"{_S}CB{_n}{_E}"
        _stash[key] = (
            f'<pre style="background-color:{_CLR_CODE_BG}; color:{_CLR_CODE_FG}; '
            f"padding:8px 10px; border-radius:4px; "
            f"font-family:'Consolas','Courier New',monospace; font-size:12px; "
            f'white-space:pre-wrap; margin:4px 0">'
            f"{code}</pre>"
        )
        _n += 1
        return key

    text = re.sub(r"```(\w*)\n(.*?)```", _stash_fenced, text, flags=re.DOTALL)

    # ── 2. Stash inline code ─────────────────────────────────────────

    def _stash_inline(m: re.Match) -> str:
        nonlocal _n
        code = _html.escape(m.group(1))
        key = f"{_S}IC{_n}{_E}"
        _stash[key] = (
            f'<code style="background-color:{_CLR_INLINE_BG}; '
            f"color:{_CLR_INLINE_FG}; padding:1px 5px; border-radius:3px; "
            f"font-family:'Consolas','Courier New',monospace; "
            f'font-size:12px">{code}</code>'
        )
        _n += 1
        return key

    text = re.sub(r"`([^`\n]+)`", _stash_inline, text)

    # ── 3. Block-level processing ────────────────────────────────────

    lines = text.split("\n")
    out: list[str] = []
    idx = 0
    in_list = False
    list_tag = ""

    def _close_list() -> None:
        nonlocal in_list, list_tag
        if in_list:
            out.append(f"</{list_tag}>")
            in_list = False
            list_tag = ""

    while idx < len(lines):
        raw = lines[idx]
        s = raw.strip()

        # ── stashed code-block placeholder ───────────────────────────
        if s.startswith(_S) and s.endswith(_E) and "CB" in s:
            _close_list()
            out.append(s)
            idx += 1
            continue

        # ── empty line ───────────────────────────────────────────────
        if not s:
            _close_list()
            out.append("")
            idx += 1
            continue

        # ── table detection ──────────────────────────────────────────
        # A table starts with a pipe-delimited row, followed by a
        # separator row (|---|---|), then data rows.
        if "|" in s and idx + 1 < len(lines):
            sep_line = lines[idx + 1].strip()
            if _is_table_separator(sep_line):
                _close_list()
                table_html, consumed = _parse_table(lines, idx)
                out.append(table_html)
                idx += consumed
                continue

        # ── heading ──────────────────────────────────────────────────
        hm = re.match(r"^(#{1,6})\s+(.+?)(?:\s+#+)?$", s)
        if hm:
            _close_list()
            lvl = len(hm.group(1))
            out.append(
                f'<p style="font-size:{_H_SIZES.get(lvl, "13px")}; '
                f'font-weight:bold; margin:6px 0 3px 0">'
                f"{_inline(hm.group(2))}</p>"
            )
            idx += 1
            continue

        # ── horizontal rule ──────────────────────────────────────────
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            _close_list()
            out.append('<hr style="margin:6px 0"/>')
            idx += 1
            continue

        # ── block-quote (supports nesting with >> ) ──────────────────
        if s.startswith(">"):
            _close_list()
            quote_lines: list[str] = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                ql = re.sub(r"^>\s?", "", lines[idx].strip())
                quote_lines.append(ql)
                idx += 1
            # Recursively render inner content (supports nested >>'s)
            inner = markdown_to_html("\n".join(quote_lines))
            out.append(
                f'<div style="border-left:3px solid {_CLR_QUOTE_BORDER}; '
                f"padding-left:8px; color:{_CLR_QUOTE_TEXT}; "
                f'margin:2px 0">{inner}</div>'
            )
            continue

        # ── task list item  (- [x] or - [ ]) ────────────────────────
        tm = re.match(r"^[-*+]\s+\[([ xX])\]\s+(.+)$", s)
        if tm:
            if not in_list or list_tag != "ul":
                _close_list()
                out.append(
                    "<ul style='margin:2px 0; list-style-type:none; "
                    "padding-left:4px'>"
                )
                in_list = True
                list_tag = "ul"
            checked = tm.group(1) in ("x", "X")
            marker = (
                f'<span style="color:{_CLR_CHECKBOX}">☑</span>'
                if checked
                else "☐"
            )
            out.append(f"<li>{marker} {_inline(tm.group(2))}</li>")
            idx += 1
            continue

        # ── unordered list item ──────────────────────────────────────
        um = re.match(r"^[-*+]\s+(.+)$", s)
        if um:
            if not in_list or list_tag != "ul":
                _close_list()
                out.append("<ul style='margin:2px 0'>")
                in_list = True
                list_tag = "ul"
            out.append(f"<li>{_inline(um.group(1))}</li>")
            idx += 1
            continue

        # ── ordered list item ────────────────────────────────────────
        om = re.match(r"^\d+[.)]\s+(.+)$", s)
        if om:
            if not in_list or list_tag != "ol":
                _close_list()
                out.append("<ol style='margin:2px 0'>")
                in_list = True
                list_tag = "ol"
            out.append(f"<li>{_inline(om.group(1))}</li>")
            idx += 1
            continue

        # ── definition list (term : definition) ─────────────────────
        dm = re.match(r"^(.+?)\s*:\s+(.+)$", s)
        if dm and not s.startswith("http") and "://" not in dm.group(1):
            _close_list()
            out.append(
                f"<p style='margin:2px 0'><b>{_inline(dm.group(1))}</b>: "
                f"{_inline(dm.group(2))}</p>"
            )
            idx += 1
            continue

        # ── regular paragraph ────────────────────────────────────────
        _close_list()
        # Support trailing double-space → <br> line break
        line_content = s
        if line_content.endswith("  "):
            line_content = line_content.rstrip() + "<br/>"
        out.append(f"<p style='margin:2px 0'>{_inline(line_content)}</p>")
        idx += 1

    _close_list()

    result = "\n".join(out)

    # ── 4. Restore stashed blocks ────────────────────────────────────
    for key, replacement in _stash.items():
        result = result.replace(key, replacement)

    return result


# =====================================================================
# Table parsing
# =====================================================================

_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _is_table_separator(line: str) -> bool:
    """Return True if *line* is a markdown table separator row."""
    return bool(_TABLE_SEP_RE.match(line.strip()))


def _parse_table_row(line: str) -> list[str]:
    """Split a pipe-delimited table row into cell strings."""
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [cell.strip() for cell in line.split("|")]


def _parse_alignments(sep_line: str) -> list[str]:
    """Parse column alignments from the separator row.

    Returns a list of ``'left'``, ``'center'``, or ``'right'``.
    """
    cells = _parse_table_row(sep_line)
    alignments: list[str] = []
    for cell in cells:
        cell = cell.strip()
        left = cell.startswith(":")
        right = cell.endswith(":")
        if left and right:
            alignments.append("center")
        elif right:
            alignments.append("right")
        else:
            alignments.append("left")
    return alignments


def _parse_table(lines: list[str], start: int) -> tuple[str, int]:
    """Parse a Markdown table starting at *start*.

    Returns ``(html_string, lines_consumed)``.
    """
    header_cells = _parse_table_row(lines[start])
    alignments = _parse_alignments(lines[start + 1])

    # Pad alignments to match header column count
    while len(alignments) < len(header_cells):
        alignments.append("left")

    # Build header
    hdr = "<tr>"
    for i, cell in enumerate(header_cells):
        align = alignments[i] if i < len(alignments) else "left"
        hdr += (
            f'<th style="border:1px solid {_CLR_TABLE_BORDER}; padding:4px 8px; '
            f"background-color:{_CLR_TABLE_HEADER_BG}; font-weight:bold; "
            f'text-align:{align}">{_inline(cell)}</th>'
        )
    hdr += "</tr>"

    # Build data rows
    rows_html: list[str] = []
    idx = start + 2
    row_num = 0
    while idx < len(lines):
        line = lines[idx].strip()
        if not line or "|" not in line:
            break
        cells = _parse_table_row(line)
        bg = _CLR_TABLE_STRIPE_BG if row_num % 2 == 1 else "transparent"
        row = "<tr>"
        for i, cell in enumerate(cells):
            align = alignments[i] if i < len(alignments) else "left"
            row += (
                f'<td style="border:1px solid {_CLR_TABLE_BORDER}; padding:4px 8px; '
                f'text-align:{align}; background-color:{bg}">'
                f"{_inline(cell)}</td>"
            )
        row += "</tr>"
        rows_html.append(row)
        row_num += 1
        idx += 1

    table = (
        f'<table style="border-collapse:collapse; margin:4px 0; '
        f'border:1px solid {_CLR_TABLE_BORDER}" cellspacing="0">'
        f"{hdr}{''.join(rows_html)}</table>"
    )
    return table, idx - start


# =====================================================================
# Inline formatting
# =====================================================================


def _inline(text: str) -> str:
    """Apply inline Markdown formatting and HTML-escape plain text."""
    text = _html.escape(text)

    # Images  ![alt](url)  — must come before links
    text = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)",
        r'<img src="\2" alt="\1" style="max-width:100%"/>',
        text,
    )

    # Bold + italic  (***text***)
    text = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", text)

    # Bold  (**text**  or  __text__)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text)

    # Italic  (*text*  or  _text_) — avoid ** overlap
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", r"<i>\1</i>", text)

    # Strikethrough  (~~text~~)
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)

    # Superscript  (^text^)
    text = re.sub(r"\^([^\^]+)\^", r"<sup>\1</sup>", text)

    # Subscript  (~text~)  — but not ~~
    text = re.sub(r"(?<!~)~(?!~)([^~]+)(?<!~)~(?!~)", r"<sub>\1</sub>", text)

    # Links  [text](url)
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        rf'<a href="\2" style="color:{_CLR_LINK}">\1</a>',
        text,
    )

    # Auto-link bare URLs (http/https)
    text = re.sub(
        r'(?<!href=")(?<!src=")(https?://[^\s<>\)]+)',
        rf'<a href="\1" style="color:{_CLR_LINK}">\1</a>',
        text,
    )

    return text
