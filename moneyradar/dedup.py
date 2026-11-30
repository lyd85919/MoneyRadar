"""基础去重。

两级判定：

1. **主键去重**：``(source, source_id)`` 相同 —— 同一平台的同一任务。
2. **内容去重**：``(source, content_hash)`` 相同 —— 同一平台的同一内容被重复发布
   （例如列表页重复、跨页重复、标题相同但描述不同等）。

不同平台之间不做内容去重：同一需求可能同时发到多个平台，属于不同渠道。
"""

from __future__ import annotations

from typing import Iterable, Sequence

from moneyradar.models import Task


def dedupe(tasks: Iterable[Task]) -> tuple[list[Task], list[Task]]:
    """返回 ``(保留的任务, 被判定为重复的任务)``。"""
    kept: list[Task] = []
    duplicates: list[Task] = []
    seen_keys: set[tuple[str, str]] = set()
    seen_hashes: set[tuple[str, str]] = set()

    for task in tasks:
        key = task.key
        hash_key = (task.source, task.content_hash)
        if key in seen_keys or hash_key in seen_hashes:
            duplicates.append(task)
            continue
        seen_keys.add(key)
        seen_hashes.add(hash_key)
        kept.append(task)
    return kept, duplicates


def merge_runs(*runs: Sequence[Task]) -> tuple[list[Task], list[Task]]:
    """合并多次采集结果并去重（用于三天连续采集测试）。"""
    merged: list[Task] = []
    for run in runs:
        merged.extend(run)
    return dedupe(merged)
