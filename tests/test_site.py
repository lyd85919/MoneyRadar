"""静态页与脱敏测试。"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from moneyradar.models import Task  # noqa: E402
from moneyradar.sanitize import PUBLIC_FIELDS, sanitize_record, sanitize_text  # noqa: E402
from moneyradar.site import collect_site_data, render_html  # noqa: E402
from moneyradar.storage import Storage  # noqa: E402


class TestSanitize(unittest.TestCase):
    def test_email(self):
        self.assertEqual(sanitize_text("联系 a.b+c@example.com 谢谢"), "联系 [已脱敏:邮箱] 谢谢")

    def test_phone(self):
        self.assertIn("[已脱敏:手机号]", sanitize_text("电话 13800138000 随时"))

    def test_wechat(self):
        self.assertIn("[已脱敏:微信]", sanitize_text("微信：abc_12345 加我"))

    def test_base64_email(self):
        # eGl1d2VpNDcyOEBnbWFpbC5jb20= -> xiuyi4728@gmail.com
        self.assertIn("[已脱敏:编码邮箱]", sanitize_text("邮箱 eGl1d2VpNDcyOEBnbWFpbC5jb20="))

    def test_long_digits(self):
        self.assertIn("[已脱敏:长数字]", sanitize_text("编号 1234567890123"))

    def test_normal_text_untouched(self):
        self.assertEqual(sanitize_text("Python 后端开发 30K"), "Python 后端开发 30K")

    def test_record_drops_unknown_keys(self):
        record = {
            "source": "v2ex", "source_id": "1", "title": "t", "url": "u",
            "author": "someone", "extra": {"wechat": "abc123"},
            "description": "a@b.com",
        }
        cleaned = sanitize_record(record)
        self.assertNotIn("author", cleaned)
        self.assertNotIn("extra", cleaned)
        self.assertIn("[已脱敏:邮箱]", cleaned["description"])
        self.assertTrue(set(cleaned) <= set(PUBLIC_FIELDS))


class TestSiteRender(unittest.TestCase):
    def _tasks(self):
        return [
            {"source": "yuanjisong", "source_id": "1", "title": "小程序开发",
             "description": "需求描述", "budget_min": 3000.0, "budget_max": 3000.0,
             "budget_type": "项目总价", "budget_raw": "¥3000", "url": "https://e/1",
             "tags": ["小程序"], "task_status": "可承接", "published_at": "2026-11-30T00:00:00+00:00"},
            {"source": "v2ex", "source_id": "2", "title": "招聘 Java",
             "description": "描述", "budget_min": 30000.0, "budget_max": 40000.0,
             "budget_type": "月薪", "budget_raw": "30-40K", "url": "https://e/2",
             "tags": ["Java"], "task_status": "未知", "published_at": None},
        ]

    def _embedded(self, html: str):
        match = re.search(
            r'<script id="data" type="application/json">(.*?)</script>', html, re.S
        )
        self.assertIsNotNone(match)
        return json.loads(match.group(1))

    def test_payload_roundtrip(self):
        html = render_html(self._tasks(), title="测试页")
        data = self._embedded(html)
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["title"], "小程序开发")
        self.assertIn("测试页", html)

    def test_html_is_self_contained(self):
        html = render_html(self._tasks())
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link rel=", html)
        self.assertNotIn("@import", html)

    def test_noindex_by_default(self):
        self.assertIn('name="robots" content="noindex', render_html(self._tasks()))

    def test_script_breakout_is_escaped(self):
        tasks = self._tasks()
        tasks[0]["title"] = "x</script><script>alert(1)</script>"
        html = render_html(tasks)
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertEqual(html.count("</script>"), 2)  # data + 主脚本
        self.assertEqual(self._embedded(html)[0]["title"], "x</script><script>alert(1)</script>")

    def test_has_time_range_filter(self):
        html = render_html(self._tasks())
        self.assertIn('id="range"', html)
        self.assertIn("inRange", html)
        self.assertIn("今日新增", html)

    def test_empty_state(self):
        html = render_html([])
        self.assertIn("没有符合条件的任务", html)

    def test_escapes_quotes_in_title(self):
        html = render_html(self._tasks(), title='A "B" <C>')
        self.assertIn("&lt;C&gt;", html)
        self.assertIn("&quot;B&quot;", html)


class TestCollectSiteData(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self._tmp.name) / "t.db")
        self.storage.upsert([
            Task(source="v2ex", source_id="1", title="联系我 a@b.com",
                 url="https://t/1", description="微信：abc_12345",
                 tags=["Python"], task_status="未知"),
        ])

    def tearDown(self):
        self.storage.close()
        self._tmp.cleanup()

    def test_returns_sanitized_whitelisted(self):
        rows = collect_site_data(self.storage, days=None)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertTrue(set(row) <= set(PUBLIC_FIELDS))
        self.assertIn("[已脱敏:邮箱]", row["title"])
        self.assertIn("[已脱敏:微信]", row["description"])
        self.assertNotIn("a@b.com", json.dumps(row, ensure_ascii=False))

    def test_days_filter(self):
        self.assertEqual(len(collect_site_data(self.storage, days=1)), 1)
        # 负窗口 = since 位于未来，应筛掉全部
        self.assertEqual(len(collect_site_data(self.storage, days=-1)), 0)


if __name__ == "__main__":
    unittest.main()
