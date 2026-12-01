"""统一命令行入口。

    python -m moneyradar collect              # 采集全部启用的来源
    python -m moneyradar collect --source v2ex --limit 20
    python -m moneyradar check                # 只做连通性检查
    python -m moneyradar stats --days 7       # 统计新增与预算覆盖率
    python -m moneyradar export --out data/tasks.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from moneyradar.config import Config
from moneyradar.pipeline import build_client, run_collect
from moneyradar.storage import Storage

STATUS_MARK = {
    "ok": "✅",
    "partial": "⚠️",
    "failed": "❌",
    "unconfigured": "🚧",
    "skipped": "⏭️",
}


def _load_config(path: str | None) -> Config:
    try:
        return Config.load(path)
    except FileNotFoundError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _print_run_report(report: Any) -> None:
    print("=" * 68)
    print(f"采集开始：{report.started_at.isoformat(timespec='seconds')}")
    print("-" * 68)
    for item in report.sources:
        mark = STATUS_MARK.get(item.status, "•")
        print(f"{mark} {item.display_name} [{item.source}] 状态={item.status} "
              f"任务={len(item.tasks)} 请求={item.requests}")
        if item.message:
            print(f"    说明：{item.message}")
        for error in item.errors[:3]:
            print(f"    错误：{error}")
    print("-" * 68)
    stats = report.storage_stats or {}
    print(
        f"写入数据库：新增 {stats.get('inserted', 0)} 条，"
        f"更新 {stats.get('updated', 0)} 条，"
        f"重复跳过 {stats.get('duplicates', 0)} 条，"
        f"运行内去重 {report.duplicates_removed} 条"
    )
    for path in report.output_files:
        print(f"输出文件：{path}")
    print("=" * 68)


def _cmd_collect(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    sample_dir = Path(args.sample_dir) if args.sample_dir else None
    report = run_collect(
        config,
        sources=args.source or None,
        limit=args.limit,
        write_samples=not args.no_samples,
        sample_dir=sample_dir,
    )
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_run_report(report)
    failed = [item for item in report.sources if item.status in ("failed", "unconfigured")]
    return 0 if not failed else 1


def _cmd_check(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    names = config.enabled_sources(args.source or None)
    client = build_client(config)
    from moneyradar.adapters import get_adapter

    exit_code = 0
    try:
        for name in names:
            options = config.source(name)
            try:
                adapter = get_adapter(name, options, client)
                result = adapter.probe()
            except Exception as exc:  # noqa: BLE001
                print(f"❌ {name}: 检查异常 {exc}")
                exit_code = 1
                continue
            mark = STATUS_MARK.get(result.status, "•")
            print(f"{mark} {name}: {result.status} | {result.message}")
            if result.status in ("failed", "unconfigured"):
                exit_code = 1
    finally:
        client.close()
    return exit_code


def _cmd_stats(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    with Storage(config.database_path) as storage:
        stats = storage.stats(days=args.days)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0

    print(f"数据库：{config.database_path}")
    print(f"任务总量：{stats['total']}（统计窗口 {stats['days']} 天）")
    print("-" * 68)
    print(f"{'来源':<12}{'总数':>6}{'新增':>6}{'有预算':>7}{'预算占比':>9}{'付费任务':>8}{'有效外包':>8}{'可承接':>7}")
    for item in stats["per_source"]:
        print(
            f"{item['source']:<12}{item['total']:>6}{item['new_since']:>6}"
            f"{item['with_budget']:>7}{item['budget_coverage'] * 100:>8.1f}%"
            f"{item['paid_tasks']:>8}{item.get('outsourcing', 0):>8}"
            f"{item.get('outsourcing_open', 0):>7}"
        )
    print("-" * 68)
    kinds = stats.get("task_kinds", {})
    print(
        "任务类型（三类独立计数）："
        f"项目外包 {kinds.get('outsourcing', 0)} | "
        f"招聘岗位 {kinds.get('recruitment', 0)} | "
        f"社区讨论 {kinds.get('discussion', 0)} | "
        f"未分类 {kinds.get('other', 0)}"
    )
    out = stats.get("outsourcing", {})
    print(
        "外包细分："
        f"可承接 {out.get('open', 0)} | "
        f"可承接且预算明确 {out.get('open_with_budget', 0)} | "
        f"已关闭 {out.get('closed', 0)} | "
        f"状态未知 {out.get('status_unknown', 0)}"
    )
    statuses = stats.get("task_statuses", {})
    print(
        "任务状态："
        f"可承接 {statuses.get('可承接', 0)} | "
        f"已关闭 {statuses.get('已关闭', 0)} | "
        f"未知 {statuses.get('未知', 0)}"
    )
    print("预算口径分布（混合比较会失真）：")
    for budget_type, info in sorted(stats.get("budget_by_type", {}).items()):
        median = f"{info['median']:,.0f} 元" if info["median"] is not None else "-"
        span = f"{info['min']:,.0f}~{info['max']:,.0f}"
        print(f"  {budget_type}: {info['count']} 条，中位数 {median}，范围 {span}")
    print("-" * 68)
    print("每日新增：")
    for row in stats["daily_new"]:
        print(f"  {row['date']}  +{row['new']}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    out = Path(args.out)
    with Storage(config.database_path) as storage:
        count = storage.export_json(out, source=args.source)
    print(f"已导出 {count} 条任务 -> {out}")
    return 0


def _cmd_digest(args: argparse.Namespace) -> int:
    """输出「今天该看的任务」清单。"""
    from moneyradar.digest import build_digest, render_markdown

    config = _load_config(args.config)
    with Storage(config.database_path) as storage:
        digest = build_digest(
            storage,
            days=args.days,
            skill=args.skill,
            min_budget=args.min_budget,
            statuses=args.status or None,
            kinds=args.kind or None,
            sources=args.source or None,
            limit=args.limit,
        )
    if args.json:
        output = json.dumps(digest, ensure_ascii=False, indent=2)
    else:
        output = render_markdown(digest)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output + ("\n" if not output.endswith("\n") else ""), encoding="utf-8")
        print(f"已生成日报 -> {out_path}（命中 {digest['total']} 条）")
    else:
        print(output)
    return 0


def _cmd_site(args: argparse.Namespace) -> int:
    """生成单文件静态页。"""
    from moneyradar.site import collect_site_data, render_html

    config = _load_config(args.config)
    with Storage(config.database_path) as storage:
        tasks = collect_site_data(storage, days=args.days, limit=args.limit)
    html = render_html(tasks, title=args.title, noindex=not args.indexable)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    size_kb = out_path.stat().st_size / 1024
    print(f"已生成静态页 -> {out_path}（{len(tasks)} 条，{size_kb:.1f} KB）")
    if args.open:
        import webbrowser

        url = out_path.resolve().as_uri()
        print(f"正在打开：{url}")
        webbrowser.open(url)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moneyradar", description="MoneyRadar —— 国内付费任务采集（M0）"
    )
    parser.add_argument("--config", help="配置文件路径（默认 config/config.toml）")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="执行采集")
    collect.add_argument("--source", action="append", help="只采集指定来源（可重复）")
    collect.add_argument("--limit", type=int, help="每个来源最多采集多少条")
    collect.add_argument("--sample-dir", help="JSON 样本输出目录")
    collect.add_argument("--no-samples", action="store_true", help="不写 JSON 文件")
    collect.add_argument("--json", action="store_true", help="以 JSON 输出运行报告")
    collect.set_defaults(func=_cmd_collect)

    check = subparsers.add_parser("check", help="连通性检查")
    check.add_argument("--source", action="append", help="只检查指定来源（可重复）")
    check.set_defaults(func=_cmd_check)

    stats = subparsers.add_parser("stats", help="统计新增与预算覆盖率")
    stats.add_argument("--days", type=int, default=7, help="统计窗口天数")
    stats.add_argument("--json", action="store_true", help="以 JSON 输出统计")
    stats.set_defaults(func=_cmd_stats)

    export = subparsers.add_parser("export", help="导出 JSON")
    export.add_argument("--out", default="data/tasks.json", help="输出文件")
    export.add_argument("--source", help="只导出指定来源")
    export.set_defaults(func=_cmd_export)

    digest = subparsers.add_parser("digest", help="生成每日可行动清单")
    digest.add_argument("--days", type=float, default=1, help="回看窗口天数（默认 1）")
    digest.add_argument("--skill", help="技能关键词（匹配标签或标题）")
    digest.add_argument("--min-budget", type=float, help="预算下限（按 budget_max）")
    digest.add_argument("--status", action="append", help="状态筛选（可重复）")
    digest.add_argument("--kind", action="append", help="任务类型筛选（可重复）")
    digest.add_argument("--source", action="append", help="来源筛选（可重复）")
    digest.add_argument("--limit", type=int, default=100, help="最多列出多少条")
    digest.add_argument("--out", help="写入文件（默认打印到终端）")
    digest.add_argument("--json", action="store_true", help="以 JSON 输出")
    digest.set_defaults(func=_cmd_digest)

    site = subparsers.add_parser("site", help="生成单文件静态页")
    site.add_argument("--out", default="site/index.html", help="输出文件")
    site.add_argument("--days", type=float, help="只包含最近 N 天的任务（默认全部）")
    site.add_argument("--limit", type=int, default=500, help="最多包含多少条")
    site.add_argument("--title", default="MoneyRadar · 付费任务雷达", help="页面标题")
    site.add_argument("--indexable", action="store_true", help="允许搜索引擎收录（默认 noindex）")
    site.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    site.set_defaults(func=_cmd_site)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
