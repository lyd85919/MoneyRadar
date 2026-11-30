"""基于离线 fixture 的适配器回归测试。

目的：**平台改版时测试先挂**，而不是线上悄悄采到 0 条。
fixture 来自真实页面的裁剪（只保留 2 条，已去除个人联系信息），
测试过程不访问网络。
"""

from __future__ import annotations

import os
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from moneyradar.adapters.eleduck import EleduckAdapter  # noqa: E402
from moneyradar.adapters.v2ex import V2exAdapter  # noqa: E402
from moneyradar.adapters.yuanjisong import YuanjisongAdapter  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


@dataclass
class _Result:
    url: str = ""
    status: int = 200
    text: str = ""
    elapsed: float = 0.0


class FakeClient:
    """按 URL 返回固定内容的假客户端。"""

    def __init__(self, routes: dict[str, str]) -> None:
        self.routes = routes
        self.request_count = 0

    def _resolve(self, url: str) -> str:
        for key, value in self.routes.items():
            if key in url:
                return value
        raise AssertionError(f"未预期的请求：{url}")

    def get_xml(self, url, params=None, headers=None, timeout=None):
        self.request_count += 1
        return self._resolve(url)

    def get_text(self, url, params=None, headers=None, timeout=None, raise_for_status=True):
        self.request_count += 1
        return _Result(url=url, text=self._resolve(url))

    def get_text_with_handshake(self, url, params=None, headers=None, timeout=None,
                                handshake_retries=2):
        self.request_count += 1
        return _Result(url=url, text=self._resolve(url))

    def close(self):
        pass


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestYuanjisongFixture(unittest.TestCase):
    def _adapter(self):
        import re

        list_html = read("yuanjisong_list.html")
        detail_tpl = read("yuanjisong_detail.html")
        ids = list(dict.fromkeys(re.findall(r"yuanjisong\.com/job/(\d+)", list_html)))
        routes: dict[str, str] = {}
        # 具体详情页先注册（否则会被列表页的 key 抢先匹配）
        for index, job_id in enumerate(ids):
            price = "15000" if index == 0 else "3500"
            routes[f"yuanjisong.com/job/{job_id}"] = detail_tpl.replace("15000", price)
        routes["yuanjisong.com/job"] = list_html
        client = FakeClient(routes)
        options = {
            "list_url_template": "https://www.yuanjisong.com/job/allcity/page{page}",
            "detail_url_template": "https://www.yuanjisong.com/job/{id}",
            "max_pages": 1,
            "fetch_detail": True,
            "max_detail_fetches": 5,
        }
        return YuanjisongAdapter(options, client), client

    def test_parses_cards(self):
        adapter, _ = self._adapter()
        result = adapter.fetch()
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.tasks), 2)

    def test_budget_and_type(self):
        adapter, _ = self._adapter()
        tasks = adapter.fetch().tasks
        for task in tasks:
            self.assertIsNotNone(task.budget_min)
            self.assertEqual(task.budget_type, "项目总价")
            self.assertTrue(task.budget_raw)
        amounts = sorted(t.budget_min for t in tasks)
        self.assertEqual(amounts, [3500.0, 15000.0])

    def test_status_from_apply_button(self):
        adapter, _ = self._adapter()
        tasks = adapter.fetch().tasks
        statuses = sorted(task.task_status for task in tasks)
        self.assertEqual(statuses, ["可承接", "已关闭"])

    def test_detail_enriched(self):
        adapter, _ = self._adapter()
        tasks = adapter.fetch().tasks
        for task in tasks:
            self.assertIsNotNone(task.published_at, "发布时间应由详情页补齐")
        self.assertEqual(tasks[0].extra.get("estimated_days"), 30.0)
        self.assertEqual(tasks[0].extra.get("daily_rate"), 500.0)

    def test_known_ids_skip_detail_fetch(self):
        """已入库的任务不应再抓详情页（请求数应只有列表页）。"""
        adapter, client = self._adapter()
        adapter.known_source_ids = {t.source_id for t in adapter._parse_cards(read("yuanjisong_list.html"))}
        adapter.fetch()
        self.assertEqual(client.request_count, 1)

    def test_layout_change_yields_zero(self):
        """选择器失效时返回 0 条，供上层告警。"""
        adapter, _ = self._adapter()
        self.assertEqual(adapter._parse_cards("<html><body>改版了</body></html>"), [])


class TestV2exFixture(unittest.TestCase):
    def _adapter(self):
        client = FakeClient({"v2ex.com/feed/jobs.xml": read("v2ex_jobs.xml")})
        options = {
            "nodes": ["jobs"],
            "feed_template": "https://www.v2ex.com/feed/{node}.xml",
            "api_template": "https://www.v2ex.com/api/topics/show.json?node_name={node}",
            "max_items_per_node": 50,
        }
        return V2exAdapter(options, client), client

    def test_parses_entries(self):
        adapter, _ = self._adapter()
        result = adapter.fetch()
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.tasks), 2)

    def test_fields(self):
        adapter, _ = self._adapter()
        for task in adapter.fetch().tasks:
            self.assertTrue(task.title)
            self.assertIn("v2ex.com/t/", task.url)
            self.assertIsNotNone(task.published_at)
            self.assertIn("酷工作", task.tags)

    def test_layout_change_yields_zero(self):
        client = FakeClient({"v2ex.com/feed/jobs.xml": "<feed></feed>"})
        adapter = V2exAdapter({"nodes": ["jobs"]}, client)
        self.assertEqual(adapter.fetch().tasks, [])


class TestEleduckFixture(unittest.TestCase):
    def _adapter(self):
        client = FakeClient({"eleduck.com/feed/latest.xml": read("eleduck_latest.xml")})
        adapter = EleduckAdapter(
            {"feed_url": "https://eleduck.com/feed/latest.xml", "max_items": 50}, client
        )
        return adapter, client

    def test_parses_items(self):
        adapter, _ = self._adapter()
        result = adapter.fetch()
        self.assertEqual(len(result.tasks), 2)
        for task in result.tasks:
            self.assertTrue(task.title)
            self.assertIn("eleduck.com/posts/", task.url)
            self.assertIsNotNone(task.published_at)
            self.assertEqual(task.task_status, "未知")

    def test_layout_change_yields_zero(self):
        client = FakeClient({"eleduck.com/feed/latest.xml": "<rss><channel></channel></rss>"})
        adapter = EleduckAdapter({"feed_url": "https://eleduck.com/feed/latest.xml"}, client)
        self.assertEqual(adapter.fetch().tasks, [])


if __name__ == "__main__":
    unittest.main()
