"""统一任务数据模型。

对外暴露的字段严格遵循 M0 规格（10 个字段），平台特有的补充信息放在
``extra`` 中：数据库会保存 ``extra``，但导出的 JSON 只包含规格字段。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# 规格字段顺序（导出 JSON 时保持该顺序）
# M0.1 在原 10 个字段基础上增加 3 个可追溯字段：
#   budget_type  预算口径（项目总价 / 日薪 / 月薪 / 年薪 / 未知），避免错误比较
#   budget_raw   命中的原始预算文本，便于人工复核
#   task_status  任务状态（可承接 / 已关闭 / 未知），无法确认时固定为「未知」
SPEC_FIELDS: tuple[str, ...] = (
    "source",
    "source_id",
    "title",
    "description",
    "budget_min",
    "budget_max",
    "budget_type",
    "budget_raw",
    "published_at",
    "url",
    "tags",
    "task_status",
    "collected_at",
)

# 任务状态常量
STATUS_OPEN = "可承接"
STATUS_CLOSED = "已关闭"
STATUS_UNKNOWN = "未知"
TASK_STATUSES = (STATUS_OPEN, STATUS_CLOSED, STATUS_UNKNOWN)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _norm_text(value: str | None) -> str:
    """归一化文本：去空白、统一小写、全角转半角（用于去重与关键词匹配）。"""
    if not value:
        return ""
    text = value.strip().lower()
    text = re.sub(r"\s+", "", text)
    return text.translate(str.maketrans("０１２３４５６７８９", "0123456789"))


@dataclass(slots=True)
class Task:
    """一条采集到的任务记录。"""

    source: str
    source_id: str
    title: str
    url: str
    description: str | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    budget_type: str = "未知"
    budget_raw: str | None = None
    published_at: datetime | None = None
    tags: list[str] = field(default_factory=list)
    task_status: str = "未知"
    collected_at: datetime = field(default_factory=utcnow)
    extra: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    def to_record(self) -> dict[str, Any]:
        """导出为规格字典（只含统一字段）。"""
        return {
            "source": self.source,
            "source_id": self.source_id,
            "title": self.title,
            "description": self.description,
            "budget_min": self.budget_min,
            "budget_max": self.budget_max,
            "budget_type": self.budget_type,
            "budget_raw": self.budget_raw,
            "published_at": _iso(self.published_at),
            "url": self.url,
            "tags": list(self.tags),
            "task_status": self.task_status,
            "collected_at": _iso(self.collected_at),
        }

    def to_json_row(self) -> dict[str, Any]:
        """导出为带附加字段的完整行（数据库 / 内部快照使用）。"""
        row = self.to_record()
        row["extra"] = self.extra
        return row

    # ------------------------------------------------------------------
    @property
    def key(self) -> tuple[str, str]:
        """主去重键：来源 + 平台内任务 ID。"""
        return (self.source, self.source_id)

    @property
    def content_hash(self) -> str:
        """内容去重键：标题 + 描述摘要，跨页重复发布也能识别。"""
        digest = hashlib.sha1()
        digest.update(self.source.encode("utf-8"))
        digest.update(_norm_text(self.title).encode("utf-8"))
        digest.update(_norm_text(self.description)[:200].encode("utf-8"))
        return digest.hexdigest()
