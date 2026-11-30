"""无界岛适配器。

**现状：公开检索未能确认「无界岛」这一付费任务平台的站点地址**（见
docs/M0-Report.md 的排查记录）。因此本适配器不会猜测域名、更不会编造数据：

* ``config.toml`` 中 ``source.wujiedao.base_url`` 为空时，采集结果状态为
  ``unconfigured``，并在报告中说明原因；
* 填写真实地址后，适配器会自动探测常见 RSS 路径
  （``/feed/latest.xml``、``/rss.xml``、``/feed.xml``、``/atom.xml``、``/rss``），
  解析不到再回退到列表页（选择器可通过配置指定）。

这样平台地址一旦确认，无需改动代码即可接入。
"""

from __future__ import annotations

from bs4 import BeautifulSoup

from moneyradar.adapters.base import (
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNCONFIGURED,
    Adapter,
    SourceResult,
)
from moneyradar.budget import parse_budget_detail
from moneyradar.classify import classify, extract_tags
from moneyradar.models import STATUS_UNKNOWN, Task
from moneyradar.rss import parse_feed
from moneyradar.textutil import absolute_url, clean_text


class WujiedaoAdapter(Adapter):
    name = "wujiedao"
    display_name = "无界岛"

    # ------------------------------------------------------------------
    def _tasks_from_feed(self, xml_text: str, base_url: str) -> list[Task]:
        max_items = int(self.options.get("max_items", 50))
        tasks: list[Task] = []
        for item in parse_feed(xml_text)[:max_items]:
            link = absolute_url(base_url, item.link or item.guid)
            source_id = link.rstrip("/").split("/")[-1] if link else ""
            if not source_id:
                continue
            title = clean_text(item.title, limit=300)
            description = clean_text(item.description, limit=2000)
            budget = parse_budget_detail(f"{title}\n{description}")
            tags = extract_tags(f"{title}\n{description}")
            info = classify(title, description)
            tasks.append(
                Task(
                    source=self.name,
                    source_id=source_id,
                    title=title or f"无界岛任务 {source_id}",
                    url=link,
                    description=description or None,
                    budget_min=budget["budget_min"],
                    budget_max=budget["budget_max"],
                    budget_type=budget["budget_type"],
                    budget_raw=budget["budget_raw"],
                    task_status=STATUS_UNKNOWN,
                    published_at=item.published_at,
                    tags=tags,
                    extra={
                        "budget_note": budget["budget_note"],
                        "budget_basis": budget["budget_basis"],
                        "status_source": "未配置站点，无法判定",
                        "task_kind": info["task_kind"],
                        "is_paid_task": info["is_paid_task"],
                        "entry": "rss",
                    },
                )
            )
        return tasks

    # ------------------------------------------------------------------
    def _tasks_from_list(self, html_text: str, base_url: str) -> list[Task]:
        max_items = int(self.options.get("max_items", 50))
        selector = self.options.get(
            "item_selector", "a[href*='/posts/'], a[href*='/task/'], a[href*='/jobs/'], a[href*='/post/']"
        )
        soup = BeautifulSoup(html_text, "html.parser")
        tasks: list[Task] = []
        seen: set[str] = set()
        for node in soup.select(selector):
            href = (node.get("href") or "").strip()
            if not href:
                continue
            url = absolute_url(base_url, href)
            if url in seen:
                continue
            seen.add(url)
            title = clean_text(node.get_text(" ", strip=True), limit=300)
            if not title:
                continue
            source_id = url.rstrip("/").split("/")[-1] or str(len(tasks) + 1)
            budget = parse_budget_detail(title)
            info = classify(title, None)
            tasks.append(
                Task(
                    source=self.name,
                    source_id=source_id,
                    title=title,
                    url=url,
                    description=None,
                    budget_min=budget["budget_min"],
                    budget_max=budget["budget_max"],
                    budget_type=budget["budget_type"],
                    budget_raw=budget["budget_raw"],
                    task_status=STATUS_UNKNOWN,
                    published_at=None,
                    tags=extract_tags(title),
                    extra={
                        "budget_note": budget["budget_note"],
                        "budget_basis": budget["budget_basis"],
                        "status_source": "未配置站点，无法判定",
                        "task_kind": info["task_kind"],
                        "is_paid_task": info["is_paid_task"],
                        "entry": "list_page",
                    },
                )
            )
            if len(tasks) >= max_items:
                break
        return tasks

    # ------------------------------------------------------------------
    def fetch(self, limit: int | None = None) -> SourceResult:
        result = SourceResult(source=self.name, display_name=self.display_name)
        base_url = str(self.options.get("base_url") or "").strip()
        if not base_url:
            result.status = STATUS_UNCONFIGURED
            result.message = (
                "未配置站点地址：公开检索未能确认「无界岛」的站点域名，"
                "因此不采集、不编造。请在 config.toml 的 source.wujiedao.base_url 填入真实地址后重跑。"
            )
            return result.finish()

        feed_candidates = list(
            self.options.get("feed_candidates")
            or ["/feed/latest.xml", "/rss.xml", "/feed.xml", "/atom.xml", "/rss"]
        )
        tasks: list[Task] = []
        for path in feed_candidates:
            url = base_url.rstrip("/") + path
            try:
                xml_text = self.client.get_xml(url)
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"{url} 不可用：{exc}")
                continue
            tasks = self._tasks_from_feed(xml_text, base_url)
            if tasks:
                break

        if not tasks:
            list_path = str(self.options.get("list_path") or "/")
            url = base_url.rstrip("/") + list_path
            try:
                html_text = self.client.get_text(url).text
                tasks = self._tasks_from_list(html_text, base_url)
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"{url} 抓取失败：{exc}")

        if limit is not None:
            tasks = tasks[:limit]

        result.tasks = tasks
        result.requests = self.requests_made
        if not tasks:
            result.status = "failed"
            result.message = "未能从该地址解析出任务数据"
        elif result.errors:
            result.status = STATUS_PARTIAL
            result.message = f"采集 {len(tasks)} 条（部分探测路径不可用）"
        else:
            result.status = STATUS_OK
            result.message = f"采集 {len(tasks)} 条"
        return result.finish()
