"""猿急送（yuanjisong.com）适配器。

采集入口：公开的「程序员兼职需求」列表页（无需登录），例如
``https://www.yuanjisong.com/job``（第 1 页）与
``https://www.yuanjisong.com/job/allcity/page2``（第 2 页起）。

列表卡片自带标题 / 详情链接 / 项目总价 / 工时 / 合作方式 / 需求描述；
「发布时间」只出现在详情页的「需求版本记录」里，因此默认抓取详情页补齐
``published_at``（可通过 ``fetch_detail = false`` 关闭以降低请求量）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from moneyradar.adapters.base import STATUS_OK, STATUS_PARTIAL, Adapter, SourceResult
from moneyradar.budget import BUDGET_TYPE_DAILY, BUDGET_TYPE_PROJECT, parse_budget_detail
from moneyradar.classify import classify, extract_tags
from moneyradar.models import STATUS_CLOSED, STATUS_OPEN, STATUS_UNKNOWN, Task
from moneyradar.textutil import clean_text

_PRICE_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
_PUBLISH_RE = re.compile(r"V\d+\s*·\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s*·\s*发布需求")
_TOTAL_RE = re.compile(r"项目总价\s*[:：]?\s*([\d,]+(?:\.\d+)?)\s*元")
_DAILY_RE = re.compile(r"预估日薪\s*[:：]?\s*([\d,]+(?:\.\d+)?)")
_HOURS_RE = re.compile(r"预估工时\s*[:：]?\s*([\d.]+)\s*天")


class YuanjisongAdapter(Adapter):
    name = "yuanjisong"
    display_name = "猿急送"

    # ------------------------------------------------------------------
    def _page_url(self, page: int) -> str:
        template = self.options.get(
            "list_url_template", "https://www.yuanjisong.com/job/allcity/page{page}"
        )
        url = template.format(page=page)
        if page <= 1:
            url = url.replace("/allcity/page1", "").replace("/page1", "")
        return url

    # ------------------------------------------------------------------
    def _parse_cards(self, html_text: str) -> list[Task]:
        soup = BeautifulSoup(html_text, "html.parser")
        cards = soup.select("div.job_card")
        tasks: list[Task] = []
        for card in cards:
            link = card.select_one("a.job_card_title_link")
            title_el = card.select_one("h4.job_card_title")
            price_el = card.select_one("div.job_card_price")
            desc_el = card.select_one("div.job_card_desc")
            if link is None or title_el is None:
                continue
            url = (link.get("href") or "").strip()
            job_id = url.rstrip("/").split("/")[-1]
            if not job_id.isdigit():
                continue
            title = clean_text(title_el.get_text(" ", strip=True), limit=300)
            description = clean_text(desc_el.get_text(" ", strip=True), limit=2000) if desc_el else None
            if description:
                description = re.sub(r"^描述[:：]\s*", "", description)

            price_text = price_el.get_text(" ", strip=True) if price_el else ""
            budget_min = budget_max = None
            note = None
            match = _PRICE_RE.search(price_text.replace(",", ""))
            if match:
                budget_min = budget_max = float(match.group(1))
                note = f"原文「{price_text.strip()}」（项目总价口径）"

            # 列表卡片上的「接单按钮」是平台给出的显式状态，不做推断：
            #   可点击（立即接单 / 需登录后接单） -> 可承接
            #   disabled 且文案为 已完成 / 已关闭 / 已结束 -> 已关闭
            #   其它情况 -> 未知
            status = STATUS_UNKNOWN
            status_source = "列表页无状态按钮"
            apply_el = card.select_one("a.job_btn_apply")
            if apply_el is not None:
                classes = " ".join(apply_el.get("class") or [])
                button_text = apply_el.get_text(" ", strip=True)
                if "disabled" in classes:
                    status_source = f"列表页按钮「{button_text}」(disabled)"
                    if any(word in button_text for word in ("已完成", "已关闭", "已结束")):
                        status = STATUS_CLOSED
                else:
                    status = STATUS_OPEN
                    status_source = f"列表页按钮「{button_text}」(可点击)"

            tag_texts = [
                span.get_text(" ", strip=True)
                for span in card.select("span.job_tag_type, span.job_tag_hours")
            ]
            tags = [t for t in tag_texts if t]
            tags.extend(extract_tags(f"{title}\n{description or ''}"))

            info = classify(title, description)
            tasks.append(
                Task(
                    source=self.name,
                    source_id=job_id,
                    title=title or f"猿急送需求 {job_id}",
                    url=url,
                    description=description or None,
                    budget_min=budget_min,
                    budget_max=budget_max,
                    budget_type=BUDGET_TYPE_PROJECT if budget_min is not None else "未知",
                    budget_raw=price_text.strip() or None,
                    published_at=None,
                    tags=list(dict.fromkeys(tags)),
                    task_status=status,
                    extra={
                        "budget_note": note,
                        "budget_basis": "explicit_label" if budget_min is not None else "none",
                        "task_kind": "项目外包" if budget_min is not None else str(info["task_kind"]),
                        "is_paid_task": True,
                        "status_source": status_source,
                        "entry": "list_page",
                        "published_note": "发布时间来自详情页「需求版本记录」",
                    },
                )
            )
        return tasks

    # ------------------------------------------------------------------
    def _enrich_from_detail(self, task: Task) -> None:
        template = self.options.get("detail_url_template", "https://www.yuanjisong.com/job/{id}")
        url = template.format(id=task.source_id)
        html_text = self.client.get_text_with_handshake(url).text
        soup = BeautifulSoup(html_text, "html.parser")
        text = soup.get_text("\n")

        match = _PUBLISH_RE.search(text)
        if match:
            local = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
            task.published_at = local.replace(tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)

        total = _TOTAL_RE.search(text)
        if total:
            value = float(total.group(1).replace(",", ""))
            task.budget_min = task.budget_max = value
            task.budget_type = BUDGET_TYPE_PROJECT
            task.budget_raw = f"项目总价 {total.group(1)} 元"
            task.extra["budget_note"] = f"原文「项目总价 {total.group(1)} 元」"
            task.extra["budget_basis"] = "explicit_label"
        daily = _DAILY_RE.search(text)
        if daily:
            # 日薪单独保留，不与项目总价混算
            task.extra["daily_rate"] = float(daily.group(1).replace(",", ""))
            task.extra["daily_rate_type"] = BUDGET_TYPE_DAILY
            task.extra["daily_rate_raw"] = f"预估日薪 {daily.group(1)} 元/天"
        hours = _HOURS_RE.search(text)
        if hours:
            task.extra["estimated_days"] = float(hours.group(1))

        desc_node = soup.select_one("div.job_desc") or soup.select_one("div.job_card_desc")
        if desc_node:
            description = clean_text(desc_node.get_text("\n", strip=True), limit=3000)
            if len(description) > len(task.description or ""):
                task.description = description

    # ------------------------------------------------------------------
    def fetch(self, limit: int | None = None) -> SourceResult:
        result = SourceResult(source=self.name, display_name=self.display_name)
        max_pages = int(self.options.get("max_pages", 3))
        tasks: list[Task] = []
        seen: set[str] = set()
        enrich_note = ""

        for page in range(1, max_pages + 1):
            url = self._page_url(page)
            try:
                html_text = self.client.get_text_with_handshake(url).text
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"第 {page} 页抓取失败：{exc}")
                break
            page_tasks = self._parse_cards(html_text)
            if not page_tasks:
                result.errors.append(f"第 {page} 页未解析出任务卡片")
                break
            for task in page_tasks:
                if task.source_id in seen:
                    continue
                seen.add(task.source_id)
                tasks.append(task)

        # 详情页补齐发布时间（默认只补「新任务」，已入库的跳过以降低请求量）
        if self.options.get("fetch_detail", True) and tasks:
            budget = int(self.options.get("max_detail_fetches", 60))
            refresh = bool(self.options.get("refresh_details", False))
            pending = [
                task for task in tasks
                if refresh or task.source_id not in self.known_source_ids
            ]
            enriched = 0
            for task in pending[:budget]:
                try:
                    self._enrich_from_detail(task)
                    enriched += 1
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"详情页 {task.source_id} 抓取失败：{exc}")
            result.message = (
                f"共 {len(tasks)} 条需求，补详情 {enriched} 条"
                f"（跳过已入库 {len(tasks) - len(pending)} 条）"
            )
            enrich_note = result.message

        if limit is not None:
            tasks = tasks[:limit]

        result.tasks = tasks
        result.requests = self.requests_made
        if not tasks:
            result.status = "failed"
            result.message = "未取到任何需求" + ("；" + "；".join(result.errors) if result.errors else "")
        elif result.errors:
            result.status = STATUS_PARTIAL
            result.message = "部分页面/详情抓取失败：" + "；".join(result.errors[:3])
        else:
            result.status = STATUS_OK
            result.message = enrich_note or f"共 {len(tasks)} 条需求"
        return result.finish()
