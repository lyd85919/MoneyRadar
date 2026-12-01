"""脱敏工具。

网页与 JSON 样本共用同一套规则，避免两处实现不一致。

只移除个人联系信息，不改写任务内容与预算：

* 邮箱（含 base64 编码邮箱）
* 中国大陆手机号
* QQ / 微信账号
* 连续 11 位以上数字
"""

from __future__ import annotations

import base64
import re
from typing import Any

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_CN_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
QQ_RE = re.compile(r"(?:QQ|qq|扣扣)\s*[:：]?\s*\d{5,12}")
WECHAT_RE = re.compile(
    r"(?:微信|wechat|WeChat|vx|VX|v信)\s*(?:号)?\s*[:：]?\s*[A-Za-z0-9_-]{5,32}"
)
# 候选 base64 片段（长度 >= 20，避免误伤普通单词）
BASE64_RE = re.compile(r"[A-Za-z0-9+/]{20,}={0,2}")
LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{11,}(?!\d)")

SANITIZERS = (
    (EMAIL_RE, "[已脱敏:邮箱]"),
    (PHONE_CN_RE, "[已脱敏:手机号]"),
    (QQ_RE, "[已脱敏:QQ]"),
    (WECHAT_RE, "[已脱敏:微信]"),
    (LONG_DIGITS_RE, "[已脱敏:长数字]"),
)

# 网页 / 样本允许公开的字段（白名单，防止 extra 里的联系方式泄漏）
PUBLIC_FIELDS = (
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
    "task_kind",
    "collected_at",
)


def _mask_base64_email(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        try:
            padded = token + "=" * (-len(token) % 4)
            decoded = base64.b64decode(padded, validate=True)
            if b"@" in decoded and all(32 <= byte < 127 for byte in decoded):
                return "[已脱敏:编码邮箱]"
        except Exception:  # noqa: BLE001
            pass
        return token

    return BASE64_RE.sub(repl, text)


def sanitize_text(value: str | None) -> str | None:
    if not value:
        return value
    text = _mask_base64_email(value)
    for pattern, replacement in SANITIZERS:
        text = pattern.sub(replacement, text)
    return text


def sanitize_record(record: dict[str, Any]) -> dict[str, Any]:
    """只保留白名单字段，并对文本字段脱敏。"""
    result: dict[str, Any] = {}
    for key in PUBLIC_FIELDS:
        if key not in record:
            continue
        value = record[key]
        if key in ("title", "description", "budget_raw") and isinstance(value, str):
            value = sanitize_text(value)
        elif key == "tags" and isinstance(value, list):
            value = [sanitize_text(tag) or "" for tag in value]
        result[key] = value
    return result
