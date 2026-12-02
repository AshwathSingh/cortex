"""T-1.4: Atlassian Document Format (Jira API v3 descriptions) to plain text.

Covers paragraphs, headings, bullet/ordered lists, code blocks, quotes/panels,
mentions, links, inline cards, emoji, hard breaks, rules and tables. Anything
unknown is not dropped: its children are rendered, so new node types degrade to
their text instead of vanishing.
"""

from typing import Any

BLOCKS = {"paragraph", "heading", "codeBlock", "blockquote", "panel", "rule", "table", "tableRow"}


def _inline(node: dict[str, Any]) -> str:
    kind = node.get("type")
    attrs = node.get("attrs") or {}
    if kind == "text":
        text = node.get("text", "")
        for mark in node.get("marks") or []:
            href = (mark.get("attrs") or {}).get("href")
            if mark.get("type") == "link" and href and href != text:
                return f"{text} ({href})"
        return text
    if kind == "mention":
        return attrs.get("text") or "@user"
    if kind == "emoji":
        return attrs.get("text") or attrs.get("shortName", "")
    if kind == "inlineCard":
        return attrs.get("url", "")
    if kind == "hardBreak":
        return "\n"
    return "".join(_inline(child) for child in node.get("content") or [])


def _block(node: dict[str, Any], indent: str = "") -> list[str]:
    """Lines for one node; blocks are separated by the caller."""
    kind = node.get("type")
    children = node.get("content") or []
    if kind in ("bulletList", "orderedList"):
        lines: list[str] = []
        for number, item in enumerate(children, 1):
            marker = f"{number}. " if kind == "orderedList" else "- "
            inner = [line for child in item.get("content") or [] for line in _block(child, indent + "  ")]
            if inner:
                lines.append(f"{indent}{marker}{inner[0].lstrip()}")
                lines.extend(inner[1:])
            else:
                # Keep the empty item instead of dropping it, so later items
                # keep their real position/number.
                lines.append(f"{indent}{marker}".rstrip())
        return lines
    if kind == "tableRow":
        cells = [" ".join(" ".join(_block(c)) for c in cell.get("content") or []) for cell in children]
        return [indent + " | ".join(cells)]
    if kind in ("blockquote", "panel", "table", "doc", "listItem"):
        return [line for child in children for line in _block(child, indent)]
    if kind == "rule":
        return [indent + "---"]
    text = _inline(node)
    if kind == "codeBlock" or kind in BLOCKS or node.get("text") is not None or not children:
        return [indent + line for line in text.split("\n")] if text else []
    # Unknown container: render its children as blocks.
    return [line for child in children for line in _block(child, indent)]


def adf_to_text(adf: Any) -> str:
    """Plain text for an ADF document. Non-ADF input (None, a v2 string) is
    returned as text, so a caller never has to branch on the API version."""
    if not adf:
        return ""
    if isinstance(adf, str):
        return adf.strip()
    if not isinstance(adf, dict):
        return ""
    return "\n".join(_block(adf)).strip()
