"""MoneyRadar M0 单元测试（标准库 unittest，无需额外依赖）。

    .venv/bin/python -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from moneyradar.budget import parse_budget, parse_budget_detail  # noqa: E402
from moneyradar.classify import classify, extract_tags  # noqa: E402
from moneyradar.dedup import dedupe  # noqa: E402
from moneyradar.models import TASK_STATUSES, Task  # noqa: E402
from moneyradar.rss import parse_feed  # noqa: E402
from moneyradar.textutil import absolute_url, clean_text  # noqa: E402


class TestBudget(unittest.TestCase):
    def test_labeled_yuan(self):
        low, high, note = parse_budget("项目总价 3000 元")
        self.assertEqual((low, high), (3000.0, 3000.0))
        self.assertIsNotNone(note)

    def test_range_k(self):
        low, high, _ = parse_budget("广告系统开发负责人 60-90K 深圳 本科")
        self.assertEqual((low, high), (60000.0, 90000.0))

    def test_range_wan(self):
        low, high, _ = parse_budget("预算：8-12万")
        self.assertEqual((low, high), (80000.0, 120000.0))

    def test_currency_symbol(self):
        low, high, _ = parse_budget("¥3000")
        self.assertEqual((low, high), (3000.0, 3000.0))

    def test_no_budget_is_none(self):
        self.assertEqual(parse_budget("今天天气不错"), (None, None, None))
        self.assertEqual(parse_budget(None), (None, None, None))
        self.assertEqual(parse_budget(""), (None, None, None))

    def test_single_value_k(self):
        low, high, _ = parse_budget("薪资 30K")
        self.assertEqual((low, high), (30000.0, 30000.0))


class TestBudgetType(unittest.TestCase):
    """预算口径必须可区分，且保留原文，避免把项目总价和月薪混在一起比较。"""

    def test_project_total(self):
        d = parse_budget_detail("项目总价 3000 元")
        self.assertEqual(d["budget_type"], "项目总价")
        self.assertEqual(d["budget_basis"], "explicit_label")
        self.assertEqual(d["budget_raw"], "项目总价 3000 元")

    def test_daily_rate(self):
        d = parse_budget_detail("预估日薪 500 /天")
        self.assertEqual(d["budget_type"], "日薪")
        self.assertEqual(d["budget_raw"], "日薪 500")

    def test_daily_rate_spaced_slash(self):
        """`/ 天`（斜杠两侧带空格）也必须识别为日薪。"""
        d = parse_budget_detail("每天补助 100 元 / 天")
        self.assertEqual(d["budget_type"], "日薪")

    def test_yearly_with_period_marker(self):
        d = parse_budget_detail("[上海张江][35-45W/年] 招聘开发运维工程师")
        self.assertEqual(d["budget_type"], "年薪")

    def test_foreign_currency_not_compared(self):
        d = parse_budget_detail("薪资：300-1000 万日元/年")
        self.assertEqual(d["budget_type"], "非人民币")

    def test_implausible_monthly_downgraded(self):
        """300 万/月不可能是月薪，降级为未知，避免污染月薪均值。"""
        d = parse_budget_detail("薪资：300–1,000 万")
        self.assertEqual(d["budget_type"], "未知")
        self.assertEqual(d["budget_basis"], "implausible_monthly")

    def test_monthly_from_k_unit(self):
        d = parse_budget_detail("广告算法 60-90K")
        self.assertEqual(d["budget_type"], "月薪")
        self.assertEqual(d["budget_basis"], "unit_convention")
        self.assertEqual(d["budget_raw"], "60-90K")

    def test_monthly_from_explicit_label(self):
        d = parse_budget_detail("月薪 20-30K")
        self.assertEqual(d["budget_type"], "月薪")
        self.assertEqual(d["budget_basis"], "explicit_label")

    def test_ambiguous_budget_is_unknown(self):
        """「预算 8-12万」无法判断是项目总价还是月薪 -> 未知，不推断。"""
        d = parse_budget_detail("预算：8-12万")
        self.assertEqual(d["budget_type"], "未知")
        self.assertEqual(d["budget_basis"], "ambiguous_label")
        self.assertIsNotNone(d["budget_raw"])

    def test_no_budget(self):
        d = parse_budget_detail("没有金额")
        self.assertIsNone(d["budget_min"])
        self.assertEqual(d["budget_type"], "未知")
        self.assertIsNone(d["budget_raw"])


class TestClassify(unittest.TestCase):
    def test_recruitment(self):
        info = classify("【招聘】后端工程师 20-40K", "负责服务端开发")
        self.assertEqual(info["task_kind"], "招聘岗位")
        self.assertTrue(info["is_paid_task"])

    def test_outsourcing(self):
        info = classify("小程序开发", "需要外包一个微信小程序，预算 3000 元")
        self.assertEqual(info["task_kind"], "项目外包")
        self.assertTrue(info["is_paid_task"])

    def test_discussion(self):
        info = classify("聊聊近期的远程工作", "分享一下我的周记")
        self.assertEqual(info["task_kind"], "社区讨论")
        self.assertFalse(info["is_paid_task"])

    def test_tags(self):
        tags = extract_tags("招聘 Java 后端工程师，熟悉 Redis 与 MySQL")
        self.assertIn("Java", tags)
        self.assertIn("后端", tags)


class TestDedup(unittest.TestCase):
    def _task(self, source_id, title="标题", description="描述"):
        return Task(
            source="v2ex",
            source_id=source_id,
            title=title,
            url=f"https://www.v2ex.com/t/{source_id}",
            description=description,
        )

    def test_same_key_is_duplicate(self):
        kept, dupes = dedupe([self._task("1"), self._task("1")])
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(dupes), 1)

    def test_same_content_different_id_is_duplicate(self):
        kept, dupes = dedupe(
            [self._task("1", "同一个标题", "同一个描述"), self._task("2", "同一个标题", "同一个描述")]
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(dupes), 1)

    def test_cross_source_not_deduplicated(self):
        a = self._task("1", "标题", "描述")
        b = Task(source="eleduck", source_id="1", title="标题", url="https://eleduck.com/posts/1",
                 description="描述")
        kept, dupes = dedupe([a, b])
        self.assertEqual(len(kept), 2)
        self.assertEqual(len(dupes), 0)


class TestModel(unittest.TestCase):
    def test_record_has_exactly_spec_fields(self):
        task = Task(source="x", source_id="1", title="t", url="u")
        record = task.to_record()
        self.assertEqual(
            sorted(record.keys()),
            sorted([
                "source", "source_id", "title", "description", "budget_min", "budget_max",
                "budget_type", "budget_raw", "published_at", "url", "tags", "task_status",
                "collected_at",
            ]),
        )
        self.assertIsNone(record["description"])
        self.assertIsNone(record["budget_min"])

    def test_defaults_are_unknown_not_inferred(self):
        task = Task(source="x", source_id="1", title="t", url="u")
        record = task.to_record()
        self.assertEqual(record["budget_type"], "未知")
        self.assertIsNone(record["budget_raw"])
        self.assertEqual(record["task_status"], "未知")
        self.assertIn(record["task_status"], TASK_STATUSES)

    def test_published_at_normalized_to_utc(self):
        task = Task(
            source="x", source_id="1", title="t", url="u",
            published_at=datetime(2026, 11, 30, 8, 4, 11, tzinfo=timezone.utc),
        )
        self.assertEqual(task.to_record()["published_at"], "2026-11-30T08:04:11+00:00")


class TestRss(unittest.TestCase):
    def test_rss_2(self):
        xml = """<?xml version="1.0"?><rss version="2.0"><channel><title>电鸭社区</title>
        <item><title><![CDATA[标题A]]></title><description><![CDATA[描述A]]></description>
        <link>https://eleduck.com/posts/abc</link><pubDate>Mon, 30 Nov 2026 02:59:47 GMT</pubDate>
        </item></channel></rss>"""
        items = parse_feed(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "标题A")
        self.assertEqual(items[0].link, "https://eleduck.com/posts/abc")
        self.assertIsNotNone(items[0].published_at)

    def test_atom(self):
        xml = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
        <title>酷工作</title><entry><title>主题B</title>
        <link rel="alternate" type="text/html" href="https://www.v2ex.com/t/123"/>
        <id>tag:www.v2ex.com,2026-11-29:/t/123</id>
        <published>2026-11-29T09:22:21Z</published>
        <content type="html"><![CDATA[<p>正文</p>]]></content></entry></feed>"""
        items = parse_feed(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "主题B")
        self.assertEqual(items[0].link, "https://www.v2ex.com/t/123")

    def test_invalid_xml(self):
        with self.assertRaises(ValueError):
            parse_feed("<not xml")


class TestTextUtil(unittest.TestCase):
    def test_strip_html(self):
        self.assertIn("正文", clean_text("<p>正文</p><script>bad()</script>"))

    def test_absolute_url(self):
        self.assertEqual(
            absolute_url("https://eleduck.com", "/posts/abc"), "https://eleduck.com/posts/abc"
        )
        self.assertEqual(
            absolute_url("https://www.yuanjisong.com", "https://other.com/x"),
            "https://other.com/x",
        )


class TestStorage(unittest.TestCase):
    """验收要求：重复采集不得产生重复记录。"""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from moneyradar.storage import Storage

        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test.db"
        self.storage = Storage(self.db_path)

    def tearDown(self):
        self.storage.close()
        self._tmp.cleanup()

    def _task(self, source_id="1", title="标题"):
        return Task(source="v2ex", source_id=source_id, title=title,
                    url=f"https://www.v2ex.com/t/{source_id}", description="描述",
                    budget_min=1000.0, budget_max=1000.0, budget_type="项目总价",
                    budget_raw="¥1000", task_status="未知")

    def test_first_insert_then_update(self):
        first = self.storage.upsert([self._task(), self._task("2", "另一条")])
        self.assertEqual((first["inserted"], first["updated"], first["duplicates"]), (2, 0, 0))

        second = self.storage.upsert([self._task(), self._task("2", "另一条")])
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["updated"], 2)
        self.assertEqual(self.storage.count(), 2)

    def test_new_item_between_runs_counts_as_insert(self):
        self.storage.upsert([self._task("1")])
        second = self.storage.upsert([self._task("1"), self._task("2", "新任务")])
        # 一条已存在 -> 更新；一条新增 -> 插入
        self.assertEqual(second["inserted"], 1)
        self.assertEqual(second["updated"], 1)

    def test_export_contains_m01_fields(self):
        self.storage.upsert([self._task()])
        row = self.storage.tasks()[0]
        for key in ("budget_type", "budget_raw", "task_status"):
            self.assertIn(key, row)

    def test_update_actually_writes_new_values(self):
        """回归：UPDATE 参数错位曾导致旧记录从未真正更新。"""
        self.storage.upsert([self._task("1", "旧标题")])
        self.storage.upsert([self._task("1", "新标题")])
        row = self.storage.tasks()[0]
        self.assertEqual(row["title"], "新标题")
        self.assertEqual(row["budget_type"], "项目总价")
        self.assertEqual(row["budget_raw"], "¥1000")
        self.assertEqual(row["task_status"], "未知")

    def test_stats_splits_three_kinds(self):
        self.storage.upsert([
            Task(source="a", source_id="1", title="外包", url="u",
                 extra={"task_kind": "项目外包"}),
            Task(source="a", source_id="2", title="招聘", url="u",
                 extra={"task_kind": "招聘岗位"}),
            Task(source="a", source_id="3", title="讨论", url="u",
                 extra={"task_kind": "社区讨论"}),
        ])
        stats = self.storage.stats()
        self.assertEqual(stats["task_kinds"]["outsourcing"], 1)
        self.assertEqual(stats["task_kinds"]["recruitment"], 1)
        self.assertEqual(stats["task_kinds"]["discussion"], 1)


class TestEvents(unittest.TestCase):
    """M1：变更追踪（新增 / 状态 / 预算 / 标题）。"""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from moneyradar.storage import Storage

        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self._tmp.name) / "t.db")

    def tearDown(self):
        self.storage.close()
        self._tmp.cleanup()

    def _task(self, **kwargs):
        base = dict(
            source="yuanjisong", source_id="1", title="标题",
            url="https://www.yuanjisong.com/job/1", description="描述",
            budget_min=1000.0, budget_max=1000.0, budget_type="项目总价",
            budget_raw="¥1000", task_status="可承接",
        )
        base.update(kwargs)
        return Task(**base)

    def test_new_event(self):
        self.storage.upsert([self._task()])
        events = self.storage.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "new")

    def test_no_event_when_nothing_changed(self):
        self.storage.upsert([self._task()])
        self.storage.upsert([self._task()])
        self.assertEqual(len(self.storage.events()), 1)  # 只有最初的 new

    def test_status_changed_event(self):
        self.storage.upsert([self._task()])
        stats = self.storage.upsert([self._task(task_status="已关闭")])
        self.assertEqual(stats["events"], 1)
        events = self.storage.events()
        changed = [e for e in events if e["event_type"] == "status_changed"]
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["old_value"], "可承接")
        self.assertEqual(changed[0]["new_value"], "已关闭")

    def test_budget_changed_event(self):
        self.storage.upsert([self._task()])
        self.storage.upsert([self._task(budget_min=2000.0, budget_max=2000.0, budget_raw="¥2000")])
        types = [e["event_type"] for e in self.storage.events()]
        self.assertIn("budget_changed", types)

    def test_title_changed_event(self):
        self.storage.upsert([self._task()])
        self.storage.upsert([self._task(title="新标题")])
        types = [e["event_type"] for e in self.storage.events()]
        self.assertIn("title_changed", types)

    def test_known_source_ids(self):
        self.storage.upsert([
            self._task(source_id="10"),
            self._task(source_id="11", title="第二条"),
        ])
        self.assertEqual(self.storage.known_source_ids("yuanjisong"), {"10", "11"})
        self.assertEqual(self.storage.known_source_ids("v2ex"), set())


class TestDigest(unittest.TestCase):
    """M1：每日可行动清单。"""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from moneyradar.storage import Storage

        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self._tmp.name) / "t.db")
        self.storage.upsert([
            Task(source="yuanjisong", source_id="1", title="Python 爬虫外包",
                 url="https://e/1", budget_min=8000.0, budget_max=8000.0,
                 budget_type="项目总价", budget_raw="¥8000", task_status="可承接",
                 tags=["Python"], extra={"task_kind": "项目外包"}),
            Task(source="v2ex", source_id="2", title="Java 后端招聘",
                 url="https://e/2", budget_min=30000.0, budget_max=40000.0,
                 budget_type="月薪", budget_raw="30-40K", task_status="未知",
                 tags=["Java"], extra={"task_kind": "招聘岗位"}),
            Task(source="yuanjisong", source_id="3", title="已结束的任务",
                 url="https://e/3", budget_min=1000.0, budget_max=1000.0,
                 budget_type="项目总价", task_status="已关闭",
                 extra={"task_kind": "项目外包"}),
        ])

    def tearDown(self):
        self.storage.close()
        self._tmp.cleanup()

    def test_counts_by_status(self):
        from moneyradar.digest import build_digest

        digest = build_digest(self.storage, days=1)
        self.assertEqual(digest["counts"]["可承接"], 1)
        self.assertEqual(digest["counts"]["未知"], 1)
        self.assertEqual(digest["counts"]["已关闭"], 1)
        self.assertEqual(digest["total"], 3)

    def test_skill_filter(self):
        from moneyradar.digest import build_digest

        digest = build_digest(self.storage, days=1, skill="python")
        self.assertEqual(digest["total"], 1)
        self.assertEqual(digest["open"][0]["title"], "Python 爬虫外包")

    def test_min_budget_filter(self):
        from moneyradar.digest import build_digest

        digest = build_digest(self.storage, days=1, min_budget=10000)
        self.assertEqual(digest["total"], 1)  # 只有月薪 30-40K 那条

    def test_status_filter(self):
        from moneyradar.digest import build_digest

        digest = build_digest(self.storage, days=1, statuses=["可承接"])
        self.assertEqual(digest["total"], 1)

    def test_markdown_rendering(self):
        from moneyradar.digest import build_digest, render_markdown

        text = render_markdown(build_digest(self.storage, days=1))
        self.assertIn("MoneyRadar 日报", text)
        self.assertIn("Python 爬虫外包", text)
        self.assertIn("可承接", text)
        self.assertIn("项目总价", text)


if __name__ == "__main__":
    unittest.main()
