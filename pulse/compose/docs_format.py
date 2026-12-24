"""Convert the pulse Markdown into plain text for Google Docs (append-only) and email bodies.

The Docs MCP tool appends plain text, so headings become UPPERCASE lines, bold markers are
dropped, and bullets become "•". Quote text is passed through unchanged.
"""

from __future__ import annotations

import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
SEPARATOR = "━" * 40


def markdown_to_text(markdown: str) -> str:
    out: list[str] = []
    for line in markdown.strip().splitlines():
        if line.startswith("# "):
            out.append(line[2:].strip())
        elif line.startswith("## "):
            out.append(line[3:].strip().upper())
        elif line.startswith("- "):
            out.append("• " + line[2:])
        else:
            out.append(_BOLD.sub(r"\1", line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def doc_section(markdown: str) -> str:
    """One week's section for the rolling doc: a separator, then the pulse as plain text."""
    return f"{SEPARATOR}\n\n{markdown_to_text(markdown)}"


def email_body(markdown: str, doc_url: str | None) -> str:
    body = markdown_to_text(markdown)
    if doc_url:
        body += f"\nFull report (all weeks): {doc_url}\n"
    return body
