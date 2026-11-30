"""每日可行动清单（digest）。

把「今天新出现的、可承接的、预算够的」任务压缩成一份 Markdown，
而不是让人翻数据库。

只做筛选与排版，不做打分、不做推荐排序（避免引入主观权重）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from moneyradar.models import STATUS_CLOSED, STATUS_OPEN, STATUS_UNKNOWN
from moneyradar.storage import Storage

STATUS_ORDER = {STATUS_OPEN: 0, STATUS_UNKNOWN: 1, STATUS_CLOSED: 2}


def _fmt_budget(task: dict[str, Any]) -> str:
    low, high = task.get("budget_min"), task.get("budget_max")
    if low is None:
        return "未标注"
    if high is None or high == low:
        amount = f"{low:,.0f}"
    else:
        amount = f"{low:,.0f}~{high:,.0f}"
    raw = task.get("budget_raw")
    suffix = f"（原文 {raw}）" if raw else ""
    return f"{task.get('budget_type') or '未知'} {amount} 元{suffix}"


def build_digest(
    storage: Storage,
    days: float = 1,
    skill: str | None = None,
    min_budget: float | None = None,
    statuses: list[str] | None = None,
    kinds: list[str] | None = None,
    sources: list[str] | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """构造日报数据。"""
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat(timespec="seconds")

    tasks = storage.search(
        since=since,
        skill=skill,
        min_budget=min_budget,
        statuses=statuses,
        kinds=kinds,
        sources=sources,
        limit=limit,
    )
    events = storage.events(since=since, limit=limit * 5)

    buckets: dict[str, list[dict[str, Any]]] = {
        STATUS_OPEN: [],
        STATUS_UNKNOWN: [],
        STATUS_CLOSED: [],
    }
    for task in tasks:
        buckets.setdefault(task.get("task_status") or STATUS_UNKNOWN, []).append(task)

    for items in buckets.values():
        items.sort(key=lambda item: (item.get("budget_max") or 0), reverse=True)

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "window_since": since,
        "filters": {
            "days": days,
            "skill": skill,
            "min_budget": min_budget,
            "statuses": statuses,
            "kinds": kinds,
            "sources": sources,
        },
        "counts": {status: len(items) for status, items in buckets.items()},
        "total": sum(len(items) for items in buckets.values()),
        "open": buckets[STATUS_OPEN],
        "unknown": buckets[STATUS_UNKNOWN],
        "closed": buckets[STATUS_CLOSED],
        "events": events,
    }


def _render_task(index: int, task: dict[str, Any]) -> list[str]:
    lines = [f"### {index}. {task['title']}"]
    lines.append(f"- 预算：{_fmt_budget(task)}")
    meta = [f"来源 {task['source']}", f"状态 {task.get('task_status') or '未知'}"]
    if task.get("published_at"):
        meta.append(f"发布 {task['published_at'][:10]}")
    if task.get("tags"):
        meta.append("标签 " + ", ".join(task["tags"][:6]))
    lines.append("- " + " · ".join(meta))
    lines.append(f"- 链接：{task['url']}")
    description = (task.get("description") or "").strip().replace("\n", " ")
    if description:
        lines.append(f"- 摘要：{description[:160]}{'…' if len(description) > 160 else ''}")
    return lines


def render_markdown(digest: dict[str, Any]) -> str:
    """把日报数据渲染成 Markdown。"""
    filters = digest["filters"]
    parts: list[str] = []
    parts.append(f"# MoneyRadar 日报 · {digest['generated_at'][:10]}")
    parts.append("")

    filter_bits = [f"最近 {filters['days']:g} 天"]
    if filters.get("skill"):
        filter_bits.append(f"技能={filters['skill']}")
    if filters.get("min_budget") is not None:
        filter_bits.append(f"预算≥{filters['min_budget']:,.0f}")
    if filters.get("statuses"):
        filter_bits.append("状态=" + "/".join(filters["statuses"]))
    parts.append("筛选：" + " · ".join(filter_bits))
    parts.append("")

    counts = digest["counts"]
    parts.append(
        f"命中 **{digest['total']}** 条：可承接 {counts.get(STATUS_OPEN, 0)} · "
        f"状态未知 {counts.get(STATUS_UNKNOWN, 0)} · 已关闭 {counts.get(STATUS_CLOSED, 0)}"
    )
    parts.append("")

    if digest["open"]:
        parts.append(f"## 可承接（{len(digest['open'])}）")
        parts.append("")
        for index, task in enumerate(digest["open"], 1):
            parts.extend(_render_task(index, task))
            parts.append("")

    if digest["unknown"]:
        parts.append(f"## 新出现但状态未知（{len(digest['unknown'])}）")
        parts.append("")
        for index, task in enumerate(digest["unknown"], 1):
            parts.extend(_render_task(index, task))
            parts.append("")

    if digest["closed"]:
        parts.append(f"## 已关闭（{len(digest['closed'])}）")
        parts.append("")
        for task in digest["closed"]:
            parts.append(f"- {task['title']} —— {task['url']}")
        parts.append("")

    interesting = [
        event for event in digest["events"]
        if event["event_type"] != "new"
    ]
    if interesting:
        parts.append("## 变更")
        parts.append("")
        label = {
            "status_changed": "状态",
            "budget_changed": "预算",
            "title_changed": "标题",
        }
        for event in interesting[:30]:
            parts.append(
                f"- [{label.get(event['event_type'], event['event_type'])}] "
                f"{event.get('title') or event['source_id']}："
                f"{event.get('old_value')} → {event.get('new_value')}"
            )
        parts.append("")

    if digest["total"] == 0:
        parts.append("_本窗口内没有符合条件的任务。_")
        parts.append("")

    return "\n".join(parts)
