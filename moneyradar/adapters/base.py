"""采集适配器基类与公共数据结构。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from moneyradar.http_client import HttpClient
from moneyradar.models import Task

# 来源状态
STATUS_OK = "ok"                # 正常采集
STATUS_PARTIAL = "partial"      # 部分成功（例如只拿到部分节点）
STATUS_FAILED = "failed"        # 失败
STATUS_UNCONFIGURED = "unconfigured"  # 该来源尚未配置可用入口
STATUS_SKIPPED = "skipped"      # 本次未运行


@dataclass
class SourceResult:
    """单个来源的采集结果。"""

    source: str
    display_name: str
    status: str = STATUS_OK
    message: str = ""
    tasks: list[Task] = field(default_factory=list)
    requests: int = 0
    errors: list[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None

    def finish(self) -> "SourceResult":
        self.finished_at = datetime.now(timezone.utc)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "display_name": self.display_name,
            "status": self.status,
            "message": self.message,
            "task_count": len(self.tasks),
            "requests": self.requests,
            "errors": self.errors,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds") if self.finished_at else None,
        }


class Adapter(ABC):
    """所有平台适配器的基类。

    每个适配器只负责：请求平台 → 解析 → 产出 :class:`~moneyradar.models.Task`。
    存储、去重、失败隔离由上层 pipeline 统一处理。
    """

    name: str = "base"
    display_name: str = "基础适配器"

    def __init__(
        self,
        options: dict[str, Any],
        client: HttpClient,
        known_source_ids: set[str] | None = None,
    ) -> None:
        self.options = options
        self.client = client
        # 已入库的 source_id：用于「只给新任务补详情」，减少重复请求
        self.known_source_ids: set[str] = set(known_source_ids or ())
        self._requests_before = client.request_count

    # ------------------------------------------------------------------
    @property
    def requests_made(self) -> int:
        return self.client.request_count - self._requests_before

    @abstractmethod
    def fetch(self, limit: int | None = None) -> SourceResult:
        """执行采集，返回结果（异常由 pipeline 捕获并隔离）。"""

    # ------------------------------------------------------------------
    def probe(self) -> SourceResult:
        """轻量连通性检查（默认复用 fetch，但 limit=1）。"""
        return self.fetch(limit=1)
