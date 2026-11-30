"""适配器注册表。

新增平台只需在此登记，CLI / pipeline 会自动发现。
"""

from __future__ import annotations

from typing import Any

from moneyradar.adapters.base import Adapter, SourceResult
from moneyradar.adapters.eleduck import EleduckAdapter
from moneyradar.adapters.v2ex import V2exAdapter
from moneyradar.adapters.wujiedao import WujiedaoAdapter
from moneyradar.adapters.yuanjisong import YuanjisongAdapter
from moneyradar.http_client import HttpClient

ADAPTERS: dict[str, type[Adapter]] = {
    V2exAdapter.name: V2exAdapter,
    EleduckAdapter.name: EleduckAdapter,
    YuanjisongAdapter.name: YuanjisongAdapter,
    WujiedaoAdapter.name: WujiedaoAdapter,
}


def available_adapters() -> list[str]:
    return list(ADAPTERS.keys())


def get_adapter(
    name: str,
    options: dict[str, Any],
    client: HttpClient,
    known_source_ids: set[str] | None = None,
) -> Adapter:
    try:
        adapter_cls = ADAPTERS[name]
    except KeyError as exc:
        raise KeyError(f"未知的来源：{name}（可用：{', '.join(available_adapters())}）") from exc
    return adapter_cls(
        options=options, client=client, known_source_ids=known_source_ids
    )


__all__ = [
    "ADAPTERS",
    "Adapter",
    "SourceResult",
    "available_adapters",
    "get_adapter",
]
