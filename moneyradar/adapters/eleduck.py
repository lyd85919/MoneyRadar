"""电鸭社区（eleduck.com）适配器。

电鸭官网首页提供官方 RSS：``https://eleduck.com/feed/latest.xml``（RSS 2.0）。

现状说明（见 docs/M0-Report.md）：

* 官方 RSS 可直接访问，每条包含标题 / 摘要 / 链接 / 发布时间；
* RSS 不含分类、薪资与预算字段；
* 帖子详情页（``/posts/{id}``）当前会 302 跳转到阿里云验证码页，
  按 M0 约束不绕过验证码，因此默认不抓详情（``fetch_detail = false``）。
"""

from __future__ import annotations

from moneyradar.adapters.base import STATUS_OK, STATUS_PARTIAL, Adapter, SourceResult
from moneyradar.budget import parse_budget_detail
from moneyradar.classify import classify, extract_tags
from moneyradar.models import STATUS_UNKNOWN, Task
from moneyradar.rss import parse_feed
from moneyradar.textutil import clean_text


class EleduckAdapter(Adapter):
    name = "eleduck"
    display_name = "电鸭社区"

    def fetch(self, limit: int | None = None) -> SourceResult:
        result = SourceResult(source=self.name, display_name=self.display_name)
        feed_url = self.options.get("feed_url", "https://eleduck.com/feed/latest.xml")
        max_items = int(self.options.get("max_items", 50))

        try:
            xml_text = self.client.get_xml(feed_url)
            items = parse_feed(xml_text)[:max_items]
        except Exception as exc:  # noqa: BLE001
            result.status = "failed"
            result.message = f"官方 RSS 不可用：{exc}"
            result.errors.append(str(exc))
            result.requests = self.requests_made
            return result.finish()

        tasks: list[Task] = []
        for item in items:
            link = item.link or item.guid
            source_id = link.rstrip("/").split("/")[-1] if link else ""
            if not source_id:
                continue
            title = clean_text(item.title, limit=300)
            description = clean_text(item.description, limit=2000)
            budget = parse_budget_detail(f"{title}\n{description}")
            tags = extract_tags(f"{title}\n{description}")
            info = classify(title, description)
            if info["task_kind"] != "社区讨论":
                tags.insert(0, str(info["task_kind"]))
            tasks.append(
                Task(
                    source=self.name,
                    source_id=source_id,
                    title=title or f"电鸭帖子 {source_id}",
                    url=link,
                    description=description or None,
                    budget_min=budget["budget_min"],
                    budget_max=budget["budget_max"],
                    budget_type=budget["budget_type"],
                    budget_raw=budget["budget_raw"],
                    published_at=item.published_at,
                    tags=tags,
                    # RSS 不提供任务状态，且详情页有验证码不可访问 -> 未知，不推断
                    task_status=STATUS_UNKNOWN,
                    extra={
                        "feed": feed_url,
                        "budget_note": budget["budget_note"],
                        "budget_basis": budget["budget_basis"],
                        "task_kind": info["task_kind"],
                        "is_paid_task": info["is_paid_task"],
                        "status_source": "rss 无状态字段，详情页需验证码不可访问",
                        "detail_fetched": False,
                        "entry": "rss",
                    },
                )
            )

        if limit is not None:
            tasks = tasks[:limit]

        result.tasks = tasks
        result.requests = self.requests_made
        if not tasks:
            result.status = "failed"
            result.message = "官方 RSS 未解析出条目"
        elif len(tasks) < max_items:
            result.status = STATUS_PARTIAL
            result.message = f"官方 RSS 仅提供 {len(tasks)} 条最新条目"
        else:
            result.status = STATUS_OK
            result.message = f"官方 RSS 采集 {len(tasks)} 条"
        return result.finish()
