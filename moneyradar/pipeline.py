"""采集编排。

职责：

* 逐个调用适配器，**单个来源失败不影响其他来源**；
* 运行内去重 + 与数据库比对去重；
* 写入 SQLite，并导出 JSON 样本；
* 产出可追溯的采集报告。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from moneyradar.adapters import get_adapter
from moneyradar.adapters.base import STATUS_FAILED, SourceResult
from moneyradar.config import Config
from moneyradar.dedup import dedupe
from moneyradar.http_client import HttpClient
from moneyradar.models import Task
from moneyradar.storage import Storage


def build_client(config: Config) -> HttpClient:
    general = config.general
    network = config.network
    return HttpClient(
        user_agent=general.get("user_agent", "MoneyRadar/0.1"),
        timeout=float(general.get("timeout_seconds", 25)),
        max_retries=int(general.get("max_retries", 3)),
        backoff=float(general.get("backoff_seconds", 1.5)),
        rate_limit=float(general.get("rate_limit_seconds", 2.0)),
        doh_enabled=bool(network.get("doh_enabled", False)),
        doh_resolvers=tuple(network.get("doh_resolvers") or ()),
        doh_hosts=tuple(network.get("doh_hosts") or ()),
    )


@dataclass
class RunReport:
    """一次采集运行的完整报告。"""

    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    sources: list[SourceResult] = field(default_factory=list)
    storage_stats: dict[str, int] = field(default_factory=dict)
    duplicates_removed: int = 0
    output_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds") if self.finished_at else None,
            "sources": [item.to_dict() for item in self.sources],
            "storage": self.storage_stats,
            "duplicates_removed_in_run": self.duplicates_removed,
            "output_files": self.output_files,
        }


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def run_collect(
    config: Config,
    sources: Sequence[str] | None = None,
    limit: int | None = None,
    storage: Storage | None = None,
    write_samples: bool = True,
    sample_dir: Path | None = None,
) -> RunReport:
    """执行一次采集。"""
    report = RunReport()
    selected = config.enabled_sources(list(sources) if sources else None)
    client = build_client(config)
    owns_storage = storage is None
    storage = storage or Storage(config.database_path)

    all_tasks: list[Task] = []
    try:
        for name in selected:
            options = config.source(name)
            try:
                known = set() if options.get("refresh_details") else storage.known_source_ids(name)
                adapter = get_adapter(name, options, client, known_source_ids=known)
                result = adapter.fetch(limit=limit)
            except Exception as exc:  # noqa: BLE001 - 来源之间互相隔离
                result = SourceResult(
                    source=name,
                    display_name=options.get("display_name", name),
                    status=STATUS_FAILED,
                    message=f"采集异常：{exc}",
                    errors=[str(exc)],
                ).finish()
            report.sources.append(result)
            all_tasks.extend(result.tasks)

        unique, duplicates = dedupe(all_tasks)
        report.duplicates_removed = len(duplicates)
        report.storage_stats = storage.upsert(unique)

        # 采集异常落盘，方便 systemd / 人发现「今天什么都没采到」
        alerts = [
            f"{item.source}: {item.status} - {item.message}"
            for item in report.sources
            if item.status in (STATUS_FAILED, "unconfigured")
        ]
        if not all_tasks:
            alerts.append("本轮所有来源均未返回数据（可能是改版 / 网络 / 反爬）")
        if alerts:
            alert_path = config.output_dir / "runs" / "ALERT.txt"
            alert_path.parent.mkdir(parents=True, exist_ok=True)
            alert_path.write_text(
                f"[{_timestamp()}] MoneyRadar 采集告警\n" + "\n".join(f"- {a}" for a in alerts) + "\n",
                encoding="utf-8",
            )
            report.output_files.append(str(alert_path))
        else:
            # 恢复正常时清掉旧告警，避免一直挂着
            stale = config.output_dir / "runs" / "ALERT.txt"
            if stale.exists():
                stale.unlink()

        if write_samples:
            stamp = _timestamp()
            out_dir = sample_dir or (config.output_dir / "collected")
            out_dir.mkdir(parents=True, exist_ok=True)
            for result in report.sources:
                if not result.tasks:
                    continue
                path = out_dir / f"{result.source}_{stamp}.json"
                payload = [task.to_record() for task in result.tasks]
                path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                report.output_files.append(str(path))

            export_path = out_dir / "tasks_latest.json"
            storage.export_json(export_path)
            report.output_files.append(str(export_path))

            run_path = out_dir / f"run_{stamp}.json"
            run_path.write_text(
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
            report.output_files.append(str(run_path))
    finally:
        client.close()
        if owns_storage:
            storage.close()

    report.finished_at = datetime.now(timezone.utc)
    return report
