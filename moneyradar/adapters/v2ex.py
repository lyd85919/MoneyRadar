"""V2EX 适配器。

优先使用官方 Atom 订阅（``/feed/{node}.xml``，每个节点 50 条，含正文与发布时间），
失败时回退到官方公开 JSON API（``/api/topics/show.json``，每节点 10 条，无需鉴权）。

不使用需要 Token 的 API v2，也不访问需要登录的页面。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from moneyradar.adapters.base import STATUS_OK, STATUS_PARTIAL, Adapter, SourceResult
from moneyradar.budget import parse_budget_detail
from moneyradar.classify import classify, extract_tags
from moneyradar.models import STATUS_CLOSED, STATUS_UNKNOWN, Task
from moneyradar.rss import feed_title, parse_feed
from moneyradar.textutil import clean_text

TOPIC_ID_RE = re.compile(r"/t/(\d+)")


class V2exAdapter(Adapter):
    name = "v2ex"
    display_name = "V2EX"

    # ------------------------------------------------------------------
    def _tasks_from_feed(self, node: str, xml_text: str) -> list[Task]:
        max_items = int(self.options.get("max_items_per_node", 50))
        node_title = feed_title(xml_text) or node
        tasks: list[Task] = []
        for item in parse_feed(xml_text)[:max_items]:
            match = TOPIC_ID_RE.search(item.link or "")
            topic_id = match.group(1) if match else (item.guid or item.link)
            if not topic_id:
                continue
            url = item.link.split("#")[0] if item.link else f"https://www.v2ex.com/t/{topic_id}"
            description = clean_text(item.description, limit=2000)
            title = clean_text(item.title, limit=300) or f"V2EX 主题 {topic_id}"
            budget = parse_budget_detail(f"{title}\n{description}")
            tags = extract_tags(f"{title}\n{description}")
            if node_title and node_title not in tags:
                tags.insert(0, node_title)
            info = classify(title, description)
            tasks.append(
                Task(
                    source=self.name,
                    source_id=topic_id,
                    title=title,
                    url=url,
                    description=description or None,
                    budget_min=budget["budget_min"],
                    budget_max=budget["budget_max"],
                    budget_type=budget["budget_type"],
                    budget_raw=budget["budget_raw"],
                    published_at=item.published_at,
                    tags=tags,
                    # Atom 订阅不含话题关闭状态，无法确认 -> 未知，不推断
                    task_status=STATUS_UNKNOWN,
                    extra={
                        "node": node,
                        "node_title": node_title,
                        "author": item.author,
                        "budget_note": budget["budget_note"],
                        "budget_basis": budget["budget_basis"],
                        "task_kind": info["task_kind"],
                        "is_paid_task": info["is_paid_task"],
                        "status_source": "atom_feed 无关闭状态字段",
                        "entry": "atom_feed",
                    },
                )
            )
        return tasks

    # ------------------------------------------------------------------
    def _tasks_from_api(self, node: str, payload: object) -> list[Task]:
        if not isinstance(payload, list):
            return []
        tasks: list[Task] = []
        for topic in payload:
            if not isinstance(topic, dict):
                continue
            topic_id = str(topic.get("id") or "")
            if not topic_id:
                continue
            title = clean_text(topic.get("title"), limit=300)
            description = clean_text(topic.get("content"), limit=2000)
            created = topic.get("created")
            published_at = None
            if isinstance(created, (int, float)):
                published_at = datetime.fromtimestamp(created, tz=timezone.utc)
            node_info = topic.get("node") or {}
            node_title = node_info.get("title") if isinstance(node_info, dict) else None
            budget = parse_budget_detail(f"{title}\n{description}")
            tags = extract_tags(f"{title}\n{description}")
            if node_title and node_title not in tags:
                tags.insert(0, node_title)
            info = classify(title, description)
            member = topic.get("member") or {}
            # API v1 有 deleted 字段：明确删除 -> 已关闭；否则仍无法确认可承接 -> 未知
            status = STATUS_CLOSED if topic.get("deleted") else STATUS_UNKNOWN
            tasks.append(
                Task(
                    source=self.name,
                    source_id=topic_id,
                    title=title or f"V2EX 主题 {topic_id}",
                    url=topic.get("url") or f"https://www.v2ex.com/t/{topic_id}",
                    description=description or None,
                    budget_min=budget["budget_min"],
                    budget_max=budget["budget_max"],
                    budget_type=budget["budget_type"],
                    budget_raw=budget["budget_raw"],
                    published_at=published_at,
                    tags=tags,
                    task_status=status,
                    extra={
                        "node": node,
                        "node_title": node_title,
                        "author": member.get("username") if isinstance(member, dict) else None,
                        "budget_note": budget["budget_note"],
                        "budget_basis": budget["budget_basis"],
                        "task_kind": info["task_kind"],
                        "is_paid_task": info["is_paid_task"],
                        "status_source": "api_v1.deleted",
                        "deleted": bool(topic.get("deleted")),
                        "entry": "json_api",
                    },
                )
            )
        return tasks

    # ------------------------------------------------------------------
    def fetch(self, limit: int | None = None) -> SourceResult:
        result = SourceResult(source=self.name, display_name=self.display_name)
        nodes = list(self.options.get("nodes") or ["jobs"])
        feed_template = self.options.get(
            "feed_template", "https://www.v2ex.com/feed/{node}.xml"
        )
        api_template = self.options.get(
            "api_template", "https://www.v2ex.com/api/topics/show.json?node_name={node}"
        )

        collected: list[Task] = []
        for node in nodes:
            try:
                xml_text = self.client.get_xml(feed_template.format(node=node))
                node_tasks = self._tasks_from_feed(node, xml_text)
                if not node_tasks:
                    payload = self.client.get_json(api_template.format(node=node))
                    node_tasks = self._tasks_from_api(node, payload)
                collected.extend(node_tasks)
            except Exception as exc:  # noqa: BLE001 - 单节点失败不影响其它节点
                result.errors.append(f"节点 {node} 采集失败：{exc}")

        if limit is not None:
            collected = collected[:limit]

        result.tasks = collected
        result.requests = self.requests_made
        if not collected:
            result.status = "failed"
            result.message = "所有节点均未取到数据" + ("；" + "；".join(result.errors) if result.errors else "")
        elif result.errors:
            result.status = STATUS_PARTIAL
            result.message = "部分节点失败：" + "；".join(result.errors)
        else:
            result.status = STATUS_OK
            result.message = f"来自 {len(nodes)} 个节点，共 {len(collected)} 条"
        return result.finish()
