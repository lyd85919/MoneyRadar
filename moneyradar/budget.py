"""从自由文本中提取预算信息。

设计原则：**宁可为空，不编造**。只有当文本中明确出现金额（带货币单位或
强上下文标签）时才返回数值，否则返回 ``None``。

M0.1 起同时保留「预算口径」，用于避免把项目总价、日薪、月薪混在一起比较：

* ``项目总价`` —— 需求方支付给工程师的总价
* ``日薪``     —— 按天计价
* ``月薪``     —— 按月计价
* ``年薪``     —— 按年计价
* ``非人民币`` —— 明确是日元/美元/港币等外币，不与人民币直接比较
* ``未知``     —— 金额存在但周期/币种无法确认，不做推断

单位统一换算为数值（不改变币种）：

* ``万`` / ``w`` → ×10000
* ``K`` / ``k``   → ×1000
* ``元`` / ``¥``  → ×1

口径依据写在 ``budget_basis`` 里，便于人工复核。
"""

from __future__ import annotations

import re
from typing import Iterable

# 金额标签：出现在金额前面时，说明这个数字就是「预算/报酬」类信息
_LABEL = r"(?:项目总价|总价|预算|预算金额|费用|报价|价格|薪资|月薪|日薪|年薪|报酬|薪酬|薪资金额)"
_NUM = r"(\d[\d,]*(?:\.\d+)?)"

# 1) 带标签的金额：预算：3000 / 项目总价 5 万 / 薪资 20-40K
_LABELED = re.compile(
    _LABEL + r"\s*[:：]?\s*"
    r"(?:[¥￥]\s*)?(?:约|大概|不低于|不高于)?\s*"
    + _NUM + r"\s*(?:[-~～—–至到]\s*(?:[¥￥]\s*)?" + _NUM + r"\s*)?"
    r"\s*(万|w|W|千|k|K|元|块)?",
)

# 2) 带单位的区间：20-40K、8-12万、5k-8k、40 万-80 万
_RANGE_UNIT = re.compile(
    _NUM + r"\s*(万|w|W|千|k|K)?\s*[-~～—–至到]\s*" + _NUM + r"\s*(万|w|W|千|k|K)"
)

# 3) 带单位的单值：30K、12万
_SINGLE_UNIT = re.compile(_NUM + r"\s*(万|w|W|千|k|K)\b")

# 4) 货币符号金额：¥3000 / ￥12000
_CURRENCY = re.compile(r"[¥￥]\s*" + _NUM)

# 5) 显式「元」：3000元
_YUAN = re.compile(_NUM + r"\s*元")

# 6) 日薪：500/天、800 元/天（允许空格）
_DAILY = re.compile(_NUM + r"\s*元?\s*/\s*天")

_UNIT_SCALE = {
    "万": 10000.0,
    "w": 10000.0,
    "W": 10000.0,
    "千": 1000.0,
    "k": 1000.0,
    "K": 1000.0,
}

BUDGET_TYPE_PROJECT = "项目总价"
BUDGET_TYPE_DAILY = "日薪"
BUDGET_TYPE_MONTHLY = "月薪"
BUDGET_TYPE_YEARLY = "年薪"
BUDGET_TYPE_FOREIGN = "非人民币"
BUDGET_TYPE_UNKNOWN = "未知"

BUDGET_TYPES = (
    BUDGET_TYPE_PROJECT,
    BUDGET_TYPE_DAILY,
    BUDGET_TYPE_MONTHLY,
    BUDGET_TYPE_YEARLY,
    BUDGET_TYPE_FOREIGN,
    BUDGET_TYPE_UNKNOWN,
)

# 人民币口径（用于比较时的白名单）
CNY_BUDGET_TYPES = (BUDGET_TYPE_PROJECT, BUDGET_TYPE_DAILY, BUDGET_TYPE_MONTHLY, BUDGET_TYPE_YEARLY)

_PROJECT_LABELS = ("项目总价", "总价", "整包", "一口价", "项目预算", "项目费用")
_DAILY_LABELS = ("日薪", "日工资", "日结")
_YEAR_LABELS = ("年薪", "年工资", "年包", "每年")
_MONTH_LABELS = ("月薪", "薪资", "月工资", "税前月薪", "每月", "月结")
_AMBIGUOUS_LABELS = ("预算", "费用", "报价", "价格", "报酬", "薪酬", "工资")

# 月薪合理性上限（元/月）。超过则认为原文可能是年薪或外币金额，
# 不足以支撑「月薪」判定，降级为「未知」而不是硬套口径。
_MONTHLY_CAP = 300000.0

# 外币标记：出现即判定为非人民币口径，不与人民币数值混算
_FOREIGN_MARKERS = (
    "日元", "円", "美元", "美金", "USD", "JPY", "港币", "HKD", "新币",
    "SGD", "欧元", "EUR", "英镑", "GBP", "加元", "CAD", "澳元", "AUD",
)

# 「/天」「/年」等周期标记（容忍斜杠两侧空格）
_PERIOD_DAY = re.compile(r"/\s*天|每天|日结")
_PERIOD_YEAR = re.compile(r"/\s*年|每年|年包|年薪")
_PERIOD_MONTH = re.compile(r"/\s*月|每月|月结|月薪")


def _to_yuan(value: str, unit: str | None) -> float:
    number = float(value.replace(",", ""))
    if unit:
        number *= _UNIT_SCALE.get(unit, 1.0)
    return round(number, 2)


def _window(compact: str, start: int, end: int, pad: int = 32) -> str:
    return compact[max(0, start - pad): end + pad]


def _classify_budget_type(raw: str, window: str) -> tuple[str, str]:
    """根据原文标签 + 上下文窗口判定预算口径，返回 ``(口径, 判定依据)``。

    只依据原文显式信息；无法确认时返回 ``未知``，不推断。
    """
    if any(marker in window for marker in _FOREIGN_MARKERS):
        return BUDGET_TYPE_FOREIGN, "currency_marker"
    if any(label in raw for label in _PROJECT_LABELS):
        return BUDGET_TYPE_PROJECT, "explicit_label"
    if any(label in raw for label in _DAILY_LABELS) or _PERIOD_DAY.search(window):
        return BUDGET_TYPE_DAILY, "explicit_label"
    if any(label in raw for label in _YEAR_LABELS) or _PERIOD_YEAR.search(window):
        return BUDGET_TYPE_YEARLY, "explicit_label"
    if any(label in raw for label in _MONTH_LABELS) or _PERIOD_MONTH.search(window):
        return BUDGET_TYPE_MONTHLY, "explicit_label"
    if any(label in raw for label in _AMBIGUOUS_LABELS):
        return BUDGET_TYPE_UNKNOWN, "ambiguous_label"
    # 只有 K/万 单位而没有周期词：按中文技术招聘惯例记为「月薪」，
    # 依据标为 unit_convention，报告中可单独复核。
    if re.search(r"\d\s*(?:万|w|W|千|k|K)", raw):
        return BUDGET_TYPE_MONTHLY, "unit_convention"
    return BUDGET_TYPE_UNKNOWN, "none"


def _detail(
    low: float | None,
    high: float | None,
    raw: str | None,
    note: str | None,
    window: str = "",
) -> dict:
    if low is None:
        return {
            "budget_min": None,
            "budget_max": None,
            "budget_type": BUDGET_TYPE_UNKNOWN,
            "budget_raw": None,
            "budget_note": None,
            "budget_basis": "none",
        }
    budget_type, basis = _classify_budget_type(raw or "", window or raw or "")
    # 月薪数值超过合理上限时降级为「未知」：原文很可能是年薪或外币，不做硬套
    if budget_type == BUDGET_TYPE_MONTHLY and low is not None and low > _MONTHLY_CAP:
        budget_type, basis = BUDGET_TYPE_UNKNOWN, "implausible_monthly"
    return {
        "budget_min": low,
        "budget_max": high,
        "budget_type": budget_type,
        "budget_raw": raw,
        "budget_note": note,
        "budget_basis": basis,
    }


def parse_budget_detail(text: str | None) -> dict:
    """解析预算并保留原始信息与口径。

    返回字段：

    * ``budget_min`` / ``budget_max`` —— 数值，无法确定时为 ``None``
    * ``budget_type`` —— 项目总价 / 日薪 / 月薪 / 年薪 / 非人民币 / 未知
    * ``budget_raw`` —— 命中的原文片段（绝不丢失原始信息）
    * ``budget_note`` —— 换算说明
    * ``budget_basis`` —— 判定依据
    """
    if not text:
        return _detail(None, None, None, None)
    compact = re.sub(r"[ \t\u3000]+", " ", text)

    match = _LABELED.search(compact)
    if match:
        low_text, unit = match.group(1), match.group(3)
        high_text = match.group(2)
        low = _to_yuan(low_text, unit)
        high = _to_yuan(high_text, unit) if high_text else low
        label = match.group(0).strip()
        return _detail(
            low, high, label, f"原文「{label}」，换算为元",
            _window(compact, match.start(), match.end()),
        )

    match = _RANGE_UNIT.search(compact)
    if match:
        # 区间两端可能只在末尾写单位（60-90K），此时首值沿用尾值单位
        low_unit = match.group(2) or match.group(4)
        high_unit = match.group(4)
        low = _to_yuan(match.group(1), low_unit)
        high = _to_yuan(match.group(3), high_unit)
        raw = match.group(0).strip()
        return _detail(
            low, high, raw, f"原文「{raw}」，换算为元",
            _window(compact, match.start(), match.end()),
        )

    match = _CURRENCY.search(compact)
    if match:
        value = _to_yuan(match.group(1), None)
        raw = match.group(0).strip()
        return _detail(
            value, value, raw, f"原文「{raw}」，换算为元",
            _window(compact, match.start(), match.end()),
        )

    match = _DAILY.search(compact)
    if match:
        value = _to_yuan(match.group(1), None)
        raw = match.group(0).strip()
        return _detail(
            value, value, raw, f"原文「{raw}」，按日薪计价",
            _window(compact, match.start(), match.end()),
        )

    match = _SINGLE_UNIT.search(compact)
    if match:
        value = _to_yuan(match.group(1), match.group(2))
        raw = match.group(0).strip()
        return _detail(
            value, value, raw, f"原文「{raw}」，换算为元",
            _window(compact, match.start(), match.end()),
        )

    match = _YUAN.search(compact)
    if match:
        value = _to_yuan(match.group(1), None)
        raw = match.group(0).strip()
        return _detail(
            value, value, raw, f"原文「{raw}」，换算为元",
            _window(compact, match.start(), match.end()),
        )

    return _detail(None, None, None, None)


def parse_budget(text: str | None) -> tuple[float | None, float | None, str | None]:
    """兼容接口：只返回 ``(budget_min, budget_max, note)``。"""
    detail = parse_budget_detail(text)
    return detail["budget_min"], detail["budget_max"], detail["budget_note"]


def parse_budget_values(text: str | None) -> tuple[float | None, float | None]:
    """只要数值、不要说明。"""
    low, high, _ = parse_budget(text)
    return low, high


def format_money(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 10000:
        return f"{value / 10000:.2f}万"
    return f"{value:.0f}"


def merge_budget(
    primary: tuple[float | None, float | None, str | None],
    fallback: tuple[float | None, float | None, str | None],
) -> tuple[float | None, float | None, str | None]:
    """优先使用结构化字段（primary），缺失时回退到文本解析（fallback）。"""
    if primary[0] is not None:
        return primary
    return fallback


def iter_sources(texts: Iterable[str | None]) -> Iterable[str]:
    for item in texts:
        if item:
            yield item
