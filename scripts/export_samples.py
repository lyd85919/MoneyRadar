"""生成脱敏采集样本（用于提交进仓库）。

真实采集结果保存在数据库与 `data/collected/`（不提交）。本脚本从数据库抽样，
对标题/描述做脱敏后写入 `data/samples/`，作为可公开提交的样本证据。

脱敏范围（只做「移除个人联系信息」，不改写任务本身的内容与预算）：

* 邮箱地址 —— 含 base64 编码的邮箱
* 中国大陆手机号
* QQ / 微信 / 其他即时通讯账号

保留：标题、描述主体、预算原文、任务状态、来源链接（便于追溯）。

用法::

    .venv/bin/python scripts/export_samples.py --limit 10
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from moneyradar.config import Config  # noqa: E402
from moneyradar.storage import Storage  # noqa: E402

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_CN_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
QQ_RE = re.compile(r"(?:QQ|qq|扣扣)\s*[:：]?\s*\d{5,12}")
WECHAT_RE = re.compile(
    r"(?:微信|wechat|WeChat|WeChat|vx|VX|v信)\s*(?:号)?\s*[:：]?\s*[A-Za-z0-9_-]{5,32}"
)
# 候选 base64 片段（长度 >= 20，避免误伤普通单词）
BASE64_RE = re.compile(r"[A-Za-z0-9+/]{20,}={0,2}")
# 连续 11 位以上数字（可能是账号 / 身份证片段）
LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{11,}(?!\d)")

SANITIZERS = (
    (EMAIL_RE, "[已脱敏:邮箱]"),
    (PHONE_CN_RE, "[已脱敏:手机号]"),
    (QQ_RE, "[已脱敏:QQ]"),
    (WECHAT_RE, "[已脱敏:微信]"),
    (LONG_DIGITS_RE, "[已脱敏:长数字]"),
)


def _mask_base64_email(text: str) -> str:
    """把 base64 编码的邮箱替换掉（原文里常见 `eGl1...=` 这种写法）。"""

    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        try:
            padded = token + "=" * (-len(token) % 4)
            decoded = base64.b64decode(padded, validate=True)
            if b"@" in decoded and all(32 <= byte < 127 for byte in decoded):
                return "[已脱敏:编码邮箱]"
        except Exception:  # noqa: BLE001 - 不是 base64 就原样保留
            pass
        return token

    return BASE64_RE.sub(repl, text)


def sanitize(value: str | None) -> str | None:
    if not value:
        return value
    text = _mask_base64_email(value)
    for pattern, replacement in SANITIZERS:
        text = pattern.sub(replacement, text)
    return text


def sanitize_record(record: dict) -> dict:
    record = dict(record)
    record["title"] = sanitize(record.get("title"))
    record["description"] = sanitize(record.get("description"))
    record["budget_raw"] = sanitize(record.get("budget_raw"))
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成脱敏采集样本")
    parser.add_argument("--config", help="配置文件路径（默认 config/config.toml）")
    parser.add_argument("--limit", type=int, default=10, help="每个来源取多少条样本")
    parser.add_argument(
        "--out", default="data/samples", help="输出目录（相对项目根）"
    )
    args = parser.parse_args(argv)

    config = Config.load(args.config)
    out_dir = config.resolve(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    index: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": str(config.database_path),
        "per_source_limit": args.limit,
        "sanitized_fields": ["title", "description", "budget_raw"],
        "sanitization_rules": [
            "邮箱（含 base64 编码邮箱）",
            "中国大陆手机号",
            "QQ / 微信账号",
            "连续 11 位以上数字",
        ],
        "sources": {},
    }

    with Storage(config.database_path) as storage:
        totals = storage.stats()
        total_map = {item["source"]: item["total"] for item in totals["per_source"]}
        for source in sorted(total_map):
            rows = storage.tasks(source=source)
            sampled = [sanitize_record(row) for row in rows[: args.limit]]
            path = out_dir / f"{source}.json"
            path.write_text(
                json.dumps(sampled, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            index["sources"][source] = {
                "total_in_db": total_map[source],
                "sampled": len(sampled),
                "file": path.name,
            }
            print(f"{source}: 数据库 {total_map[source]} 条，导出脱敏样本 {len(sampled)} 条 -> {path}")

    index_path = out_dir / "index.json"
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"索引 -> {index_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
