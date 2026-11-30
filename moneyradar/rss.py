"""RSS / Atom 订阅解析。

支持 RSS 2.0 与 Atom 1.0 两种格式，输出统一的 :class:`FeedItem`。
V2EX（Atom）、电鸭（RSS 2.0）以及未来的无界岛探测都复用这里。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


@dataclass
class FeedItem:
    """订阅条目。"""

    title: str = ""
    link: str = ""
    description: str = ""
    published_at: datetime | None = None
    guid: str = ""
    author: str = ""
    categories: list[str] = field(default_factory=list)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def feed_title(xml_text: str) -> str:
    """取订阅频道标题（RSS 的 channel/title 或 Atom 的 feed/title）。"""
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return ""
    tag = root.tag.split("}")[-1].lower()
    if tag == "feed":
        return (root.findtext("a:title", default="", namespaces=ATOM_NS) or "").strip()
    node = root.find("./channel/title")
    if node is None:
        node = root.find(".//title")
    return ((node.text or "").strip() if node is not None else "")


def parse_feed(xml_text: str) -> list[FeedItem]:
    """解析 RSS 2.0 / Atom 1.0 文本，返回条目列表。"""
    if not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        raise ValueError(f"订阅内容解析失败: {exc}") from exc

    tag = root.tag.split("}")[-1].lower()
    items: list[FeedItem] = []

    if tag == "rss" or root.find(".//item") is not None:
        for node in root.findall(".//item"):
            items.append(
                FeedItem(
                    title=(node.findtext("title") or "").strip(),
                    link=(node.findtext("link") or "").strip(),
                    description=(node.findtext("description") or "").strip(),
                    published_at=_parse_datetime(node.findtext("pubDate")),
                    guid=(node.findtext("guid") or "").strip(),
                    author=(node.findtext("author") or "").strip(),
                    categories=[
                        (cat.text or "").strip()
                        for cat in node.findall("category")
                        if (cat.text or "").strip()
                    ],
                )
            )
        return items

    if tag == "feed":
        for node in root.findall("a:entry", ATOM_NS):
            link = ""
            link_node = node.find("a:link", ATOM_NS)
            if link_node is not None:
                link = (link_node.get("href") or "").strip()
            categories = [
                (cat.get("term") or "").strip()
                for cat in node.findall("a:category", ATOM_NS)
                if (cat.get("term") or "").strip()
            ]
            items.append(
                FeedItem(
                    title=(node.findtext("a:title", default="", namespaces=ATOM_NS) or "").strip(),
                    link=link,
                    description=(node.findtext("a:content", default="", namespaces=ATOM_NS) or "").strip(),
                    published_at=_parse_datetime(node.findtext("a:published", namespaces=ATOM_NS)),
                    guid=(node.findtext("a:id", default="", namespaces=ATOM_NS) or "").strip(),
                    author=(
                        (node.findtext("a:author/a:name", default="", namespaces=ATOM_NS) or "").strip()
                    ),
                    categories=categories,
                )
            )
        return items

    return items
