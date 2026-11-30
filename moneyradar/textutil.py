"""文本处理小工具。"""

from __future__ import annotations

import html as html_module
import re

_TAG_RE = re.compile(r"<[^>]+>")
_BLANK_RE = re.compile(r"[ \t\u3000]+")


def strip_html(raw: str | None) -> str:
    """把 HTML 片段转成纯文本（保留换行结构）。"""
    if not raw:
        return ""
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html_module.unescape(text)
    text = _BLANK_RE.sub(" ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def clean_text(raw: str | None, limit: int | None = None) -> str:
    """纯文本 + 可选长度截断。"""
    text = strip_html(raw)
    if limit and len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def absolute_url(base: str, link: str | None) -> str:
    """把相对链接补全为绝对链接。"""
    if not link:
        return ""
    if link.startswith("http://") or link.startswith("https://"):
        return link
    if link.startswith("//"):
        return "https:" + link
    if not base:
        return link
    if link.startswith("/"):
        parts = base.split("/", 3)
        root = "/".join(parts[:3]) if len(parts) > 2 else base
        return root.rstrip("/") + link
    return base.rstrip("/") + "/" + link
