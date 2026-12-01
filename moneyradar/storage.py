"""SQLite 存储层。

只负责持久化与查询，不含任何平台相关逻辑。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from moneyradar.models import Task

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,
    source_id     TEXT NOT NULL,
    title         TEXT NOT NULL,
    description   TEXT,
    budget_min    REAL,
    budget_max    REAL,
    budget_type   TEXT,
    budget_raw    TEXT,
    published_at  TEXT,
    url           TEXT NOT NULL,
    tags          TEXT NOT NULL DEFAULT '[]',
    task_status   TEXT,
    collected_at  TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    seen_count    INTEGER NOT NULL DEFAULT 1,
    task_kind     TEXT,
    is_paid_task  INTEGER,
    budget_note   TEXT,
    extra         TEXT,
    UNIQUE (source, source_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_source_hash ON tasks (source, content_hash);
CREATE INDEX IF NOT EXISTS idx_tasks_first_seen ON tasks (first_seen_at);
CREATE INDEX IF NOT EXISTS idx_tasks_source ON tasks (source);

-- 任务变更事件：用于「今天新来了什么 / 什么被关闭了」
CREATE TABLE IF NOT EXISTS task_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     INTEGER NOT NULL,
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    event_type  TEXT NOT NULL,   -- new / status_changed / budget_changed / title_changed
    old_value   TEXT,
    new_value   TEXT,
    detected_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_detected ON task_events (detected_at);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events (task_id);
"""

EVENT_NEW = "new"
EVENT_STATUS_CHANGED = "status_changed"
EVENT_BUDGET_CHANGED = "budget_changed"
EVENT_TITLE_CHANGED = "title_changed"


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


class Storage:
    """任务仓库。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    # ------------------------------------------------------------------
    def _migrate(self) -> None:
        """为旧版数据库补齐新列（M0 -> M0.1），不丢历史数据。"""
        existing = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)")
        }
        additions = {
            "budget_type": "TEXT",
            "budget_raw": "TEXT",
            "task_status": "TEXT",
        }
        for column, decl in additions.items():
            if column not in existing:
                self._conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {decl}")
        # 历史行缺值时补成显式的「未知」，而不是留 NULL（NULL 不是「推断」，只是未采集）
        self._conn.execute("UPDATE tasks SET task_status = '未知' WHERE task_status IS NULL")
        self._conn.execute("UPDATE tasks SET budget_type = '未知' WHERE budget_type IS NULL")

    # ------------------------------------------------------------------
    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    def _record_event(
        self,
        task_id: int,
        source: str,
        source_id: str,
        event_type: str,
        old_value: str | None,
        new_value: str | None,
        now: str,
    ) -> None:
        self._conn.execute(
            "INSERT INTO task_events "
            "(task_id, source, source_id, event_type, old_value, new_value, detected_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (task_id, source, source_id, event_type, old_value, new_value, now),
        )

    @staticmethod
    def _budget_signature(row: Any) -> tuple:
        return (row["budget_min"], row["budget_max"], row["budget_type"])

    def upsert(self, tasks: Iterable[Task]) -> dict[str, int]:
        """写入任务，返回统计，并记录变更事件。

        ``{"inserted", "updated", "duplicates", "events"}``
        """
        stats = {"inserted": 0, "updated": 0, "duplicates": 0, "events": 0}
        now = _iso(datetime.now(timezone.utc))
        for task in tasks:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE source = ? AND source_id = ?",
                (task.source, task.source_id),
            ).fetchone()
            if row is not None:
                # 变更检测：状态 / 预算 / 标题
                if (row["task_status"] or "未知") != (task.task_status or "未知"):
                    self._record_event(
                        row["id"], task.source, task.source_id, EVENT_STATUS_CHANGED,
                        row["task_status"] or "未知", task.task_status or "未知", now,
                    )
                    stats["events"] += 1
                new_budget = (task.budget_min, task.budget_max, task.budget_type)
                if self._budget_signature(row) != new_budget:
                    self._record_event(
                        row["id"], task.source, task.source_id, EVENT_BUDGET_CHANGED,
                        json.dumps(
                            {
                                "min": row["budget_min"],
                                "max": row["budget_max"],
                                "type": row["budget_type"],
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {"min": task.budget_min, "max": task.budget_max, "type": task.budget_type},
                            ensure_ascii=False,
                        ),
                        now,
                    )
                    stats["events"] += 1
                if (row["title"] or "") != (task.title or ""):
                    self._record_event(
                        row["id"], task.source, task.source_id, EVENT_TITLE_CHANGED,
                        row["title"], task.title, now,
                    )
                    stats["events"] += 1

                self._conn.execute(
                    """
                    UPDATE tasks
                       SET title = ?, description = ?, budget_min = ?, budget_max = ?,
                           budget_type = ?, budget_raw = ?,
                           published_at = ?, url = ?, tags = ?, task_status = ?,
                           collected_at = ?,
                           content_hash = ?, last_seen_at = ?, seen_count = seen_count + 1,
                           task_kind = ?, is_paid_task = ?, budget_note = ?, extra = ?
                     WHERE id = ?
                    """,
                    (
                        task.title,
                        task.description,
                        task.budget_min,
                        task.budget_max,
                        task.budget_type,
                        task.budget_raw,
                        _iso(task.published_at),
                        task.url,
                        json.dumps(task.tags, ensure_ascii=False),
                        task.task_status,
                        _iso(task.collected_at),
                        task.content_hash,
                        now,
                        task.extra.get("task_kind"),
                        1 if task.extra.get("is_paid_task") else 0,
                        task.extra.get("budget_note"),
                        json.dumps(task.extra, ensure_ascii=False),
                        row["id"],
                    ),
                )
                stats["updated"] += 1
                continue

            dup = self._conn.execute(
                "SELECT id FROM tasks WHERE source = ? AND content_hash = ?",
                (task.source, task.content_hash),
            ).fetchone()
            if dup is not None:
                self._conn.execute(
                    "UPDATE tasks SET last_seen_at = ?, seen_count = seen_count + 1 WHERE id = ?",
                    (now, dup["id"]),
                )
                stats["duplicates"] += 1
                continue

            cursor = self._conn.execute(
                """
                INSERT INTO tasks (
                    source, source_id, title, description, budget_min, budget_max,
                    budget_type, budget_raw, published_at, url, tags, task_status,
                    collected_at, content_hash,
                    first_seen_at, last_seen_at, seen_count,
                    task_kind, is_paid_task, budget_note, extra
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    task.source,
                    task.source_id,
                    task.title,
                    task.description,
                    task.budget_min,
                    task.budget_max,
                    task.budget_type,
                    task.budget_raw,
                    _iso(task.published_at),
                    task.url,
                    json.dumps(task.tags, ensure_ascii=False),
                    task.task_status,
                    _iso(task.collected_at),
                    task.content_hash,
                    now,
                    now,
                    1,
                    task.extra.get("task_kind"),
                    1 if task.extra.get("is_paid_task") else 0,
                    task.extra.get("budget_note"),
                    json.dumps(task.extra, ensure_ascii=False),
                ),
            )
            self._record_event(
                int(cursor.lastrowid), task.source, task.source_id,
                EVENT_NEW, None, task.task_status or "未知", now,
            )
            stats["inserted"] += 1
            stats["events"] += 1
        self._conn.commit()
        return stats

    # ------------------------------------------------------------------
    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()
        return int(row["c"])

    def known_source_ids(self, source: str) -> set[str]:
        """该来源已入库的 source_id 集合（用于增量补详情）。"""
        return {
            str(row["source_id"])
            for row in self._conn.execute(
                "SELECT source_id FROM tasks WHERE source = ?", (source,)
            )
        }

    # ------------------------------------------------------------------
    def search(
        self,
        since: str | None = None,
        skill: str | None = None,
        min_budget: float | None = None,
        statuses: list[str] | None = None,
        kinds: list[str] | None = None,
        sources: list[str] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """按条件检索任务（供日报 / 筛选使用）。"""
        clauses: list[str] = []
        params: list[Any] = []
        if since:
            clauses.append("first_seen_at >= ?")
            params.append(since)
        if min_budget is not None:
            clauses.append("budget_max >= ?")
            params.append(min_budget)
        if statuses:
            clauses.append(f"task_status IN ({','.join('?' * len(statuses))})")
            params.extend(statuses)
        if kinds:
            clauses.append(f"task_kind IN ({','.join('?' * len(kinds))})")
            params.extend(kinds)
        if sources:
            clauses.append(f"source IN ({','.join('?' * len(sources))})")
            params.extend(sources)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        cursor = self._conn.execute(
            "SELECT * FROM tasks" + where + " ORDER BY first_seen_at DESC, id DESC", params
        )
        rows: list[dict[str, Any]] = []
        needle = (skill or "").strip().lower()
        for row in cursor:
            tags = json.loads(row["tags"] or "[]")
            if needle:
                haystack = " ".join(tags).lower() + " " + (row["title"] or "").lower()
                if needle not in haystack:
                    continue
            rows.append(
                {
                    "source": row["source"],
                    "source_id": row["source_id"],
                    "title": row["title"],
                    "description": row["description"],
                    "budget_min": row["budget_min"],
                    "budget_max": row["budget_max"],
                    "budget_type": row["budget_type"],
                    "budget_raw": row["budget_raw"],
                    "published_at": row["published_at"],
                    "url": row["url"],
                    "tags": tags,
                    "task_status": row["task_status"],
                    "task_kind": row["task_kind"],
                    "first_seen_at": row["first_seen_at"],
                    "collected_at": row["collected_at"],
                }
            )
            if len(rows) >= limit:
                break
        return rows

    # ------------------------------------------------------------------
    def events(self, since: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        """变更事件（附带任务标题 / 链接，便于直接展示）。"""
        sql = (
            "SELECT e.*, t.title, t.url FROM task_events e "
            "JOIN tasks t ON t.id = e.task_id"
        )
        params: list[Any] = []
        if since:
            sql += " WHERE e.detected_at >= ?"
            params.append(since)
        sql += " ORDER BY e.detected_at DESC, e.id DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in self._conn.execute(sql, params)]

    def tasks(self, source: str | None = None) -> list[dict[str, Any]]:
        """按规格字段导出全部任务。"""
        if source:
            cursor = self._conn.execute(
                "SELECT * FROM tasks WHERE source = ? ORDER BY id", (source,)
            )
        else:
            cursor = self._conn.execute("SELECT * FROM tasks ORDER BY id")
        result = []
        for row in cursor:
            result.append(
                {
                    "source": row["source"],
                    "source_id": row["source_id"],
                    "title": row["title"],
                    "description": row["description"],
                    "budget_min": row["budget_min"],
                    "budget_max": row["budget_max"],
                    "budget_type": row["budget_type"],
                    "budget_raw": row["budget_raw"],
                    "published_at": row["published_at"],
                    "url": row["url"],
                    "tags": json.loads(row["tags"] or "[]"),
                    "task_status": row["task_status"],
                    "collected_at": row["collected_at"],
                }
            )
        return result

    # ------------------------------------------------------------------
    def stats(self, days: int = 7) -> dict[str, Any]:
        """统计：总量、每日新增、各来源覆盖率、三类任务独立计数、状态与预算口径分布。"""
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        today = datetime.now(timezone.utc).date().isoformat()
        total = self.count()

        per_source: list[dict[str, Any]] = []
        grouped: dict[str, dict[str, Any]] = {}
        overall = {
            "outsourcing": 0,  # 项目外包
            "recruitment": 0,  # 招聘岗位
            "discussion": 0,   # 社区讨论
            "other": 0,
            # 外包细分
            "outsourcing_open": 0,             # 可承接外包
            "outsourcing_open_with_budget": 0,  # 可承接且预算明确
            "outsourcing_closed": 0,           # 已关闭
            "outsourcing_status_unknown": 0,   # 状态未知
        }
        status_totals: dict[str, int] = {}
        budget_type_totals: dict[str, int] = {}

        for row in self._conn.execute("SELECT * FROM tasks"):
            bucket = grouped.setdefault(
                row["source"],
                {
                    "source": row["source"],
                    "total": 0,
                    "new_since": 0,
                    "new_today": 0,
                    "with_budget": 0,
                    "with_published_at": 0,
                    "paid_tasks": 0,
                    "budget_sum": 0.0,
                    "budget_samples": 0,
                    "kinds": {},
                    "statuses": {},
                    "budget_types": {},
                    "outsourcing": 0,
                    "outsourcing_open": 0,
                },
            )
            bucket["total"] += 1
            if (row["first_seen_at"] or "") >= since:
                bucket["new_since"] += 1
            if (row["first_seen_at"] or "").startswith(today):
                bucket["new_today"] += 1
            if row["budget_min"] is not None:
                bucket["with_budget"] += 1
                bucket["budget_sum"] += float(row["budget_max"] or row["budget_min"])
                bucket["budget_samples"] += 1
            if row["published_at"]:
                bucket["with_published_at"] += 1
            if row["is_paid_task"]:
                bucket["paid_tasks"] += 1

            status = row["task_status"] or "未知"
            bucket["statuses"][status] = bucket["statuses"].get(status, 0) + 1
            status_totals[status] = status_totals.get(status, 0) + 1

            kind = row["task_kind"] or "未分类"
            bucket["kinds"][kind] = bucket["kinds"].get(kind, 0) + 1
            if kind == "项目外包":
                overall["outsourcing"] += 1
                bucket["outsourcing"] += 1
                if status == "可承接":
                    bucket["outsourcing_open"] += 1
                    overall["outsourcing_open"] += 1
                    if row["budget_min"] is not None:
                        overall["outsourcing_open_with_budget"] += 1
                elif status == "已关闭":
                    overall["outsourcing_closed"] += 1
                else:
                    overall["outsourcing_status_unknown"] += 1
            elif kind == "招聘岗位":
                overall["recruitment"] += 1
            elif kind == "社区讨论":
                overall["discussion"] += 1
            else:
                overall["other"] += 1

            btype = row["budget_type"] or "未知"
            bucket["budget_types"][btype] = bucket["budget_types"].get(btype, 0) + 1
            budget_type_totals[btype] = budget_type_totals.get(btype, 0) + 1

        daily = [
            {"date": row["date"], "new": int(row["new"])}
            for row in self._conn.execute(
                "SELECT substr(first_seen_at, 1, 10) AS date, COUNT(*) AS new "
                "FROM tasks GROUP BY date ORDER BY date"
            )
        ]

        for bucket in grouped.values():
            bucket["budget_coverage"] = (
                round(bucket["with_budget"] / bucket["total"], 4) if bucket["total"] else 0.0
            )
            bucket["avg_budget_max"] = (
                round(bucket["budget_sum"] / bucket["budget_samples"], 2)
                if bucket["budget_samples"]
                else None
            )
            bucket.pop("budget_sum")
            bucket.pop("budget_samples")
            per_source.append(bucket)

        # 预算均值/中位数按口径分开计算，避免把「项目总价」和「月薪」混在一起比较
        values_by_type: dict[str, list[float]] = {}
        for row in self._conn.execute(
            "SELECT budget_type, COALESCE(budget_max, budget_min) AS v "
            "FROM tasks WHERE budget_min IS NOT NULL"
        ):
            values_by_type.setdefault(row["budget_type"] or "未知", []).append(float(row["v"]))

        def _median(numbers: list[float]) -> float | None:
            if not numbers:
                return None
            ordered = sorted(numbers)
            mid = len(ordered) // 2
            if len(ordered) % 2:
                return round(ordered[mid], 2)
            return round((ordered[mid - 1] + ordered[mid]) / 2, 2)

        budget_by_type: dict[str, dict[str, Any]] = {}
        for budget_type, values in values_by_type.items():
            budget_by_type[budget_type] = {
                "count": len(values),
                "avg": round(sum(values) / len(values), 2),
                "median": _median(values),
                "min": round(min(values), 2),
                "max": round(max(values), 2),
            }

        task_kinds = {
            "outsourcing": overall["outsourcing"],
            "recruitment": overall["recruitment"],
            "discussion": overall["discussion"],
            "other": overall["other"],
        }
        outsourcing_summary = {
            "total": overall["outsourcing"],
            "open": overall["outsourcing_open"],
            "open_with_budget": overall["outsourcing_open_with_budget"],
            "closed": overall["outsourcing_closed"],
            "status_unknown": overall["outsourcing_status_unknown"],
        }

        return {
            "total": total,
            "days": days,
            "per_source": sorted(per_source, key=lambda item: item["source"]),
            "task_kinds": task_kinds,
            "outsourcing": outsourcing_summary,
            "task_statuses": status_totals,
            "budget_types": budget_type_totals,
            "budget_by_type": budget_by_type,
            "daily_new": daily,
            "generated_at": _iso(datetime.now(timezone.utc)),
        }

    # ------------------------------------------------------------------
    def export_json(self, path: str | Path, source: str | None = None) -> int:
        """导出为 JSON（只含规格字段）。"""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = self.tasks(source=source)
        with target.open("w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False, indent=2)
        return len(rows)
