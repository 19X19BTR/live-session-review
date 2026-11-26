#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTML 报告渲染的单元测试。"""
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from live_review.metrics import build_metrics  # noqa: E402
from live_review.models import Order, Session  # noqa: E402
from live_review.report import render_html, write_report  # noqa: E402


def make_metrics(product="面膜", paid=1000, refund=100):
    session = Session("S1", datetime(2026, 11, 20, 19, 0), datetime(2026, 11, 20, 21, 0),
                      peak_online=100, total_viewers=1000, new_followers=20)
    orders = [Order("o1", product, "护肤", Decimal(str(paid)), Decimal(str(refund)),
                    datetime(2026, 11, 20, 19, 30))]
    return build_metrics(session, orders)


class TestRender(unittest.TestCase):
    def test_包含核心指标(self):
        html = render_html([make_metrics()])
        self.assertIn("直播场次复盘报告", html)
        self.assertIn("S1", html)
        self.assertIn("面膜", html)
        self.assertIn("GMV", html)
        self.assertIn("退款率", html)

    def test_单场没有对比表(self):
        html = render_html([make_metrics()])
        self.assertIn("只导入了一场", html)

    def test_多场有对比表(self):
        m1 = make_metrics()
        m2 = make_metrics(product="精华", paid=2000, refund=0)
        m2.session = Session("S2", datetime(2026, 11, 21, 19, 0), datetime(2026, 11, 21, 21, 0),
                             total_viewers=800, new_followers=30)
        html = render_html([m1, m2])
        self.assertIn("场次横向对比", html)
        self.assertIn("S1", html)
        self.assertIn("S2", html)

    def test_商品名里的HTML被转义(self):
        html = render_html([make_metrics(product="<script>alert(1)</script>")])
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_空数据(self):
        self.assertIn("没有数据", render_html([]))

    def test_没有商品时提示(self):
        session = Session("S1", datetime(2026, 11, 20, 19, 0), datetime(2026, 11, 20, 20, 0))
        html = render_html([build_metrics(session, [])])
        self.assertIn("没有归场订单", html)

    def test_诊断区块出现(self):
        html = render_html([make_metrics(paid=1000, refund=400)])
        self.assertIn("诊断结论", html)
        self.assertIn("退款率", html)

    def test_完整HTML结构(self):
        html = render_html([make_metrics()])
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("</html>", html)
        self.assertIn("<style>", html)      # 样式内联，不依赖外部 CDN


class TestWriteReport(unittest.TestCase):
    def test_落盘(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sub" / "report.html"
            session = Session("S1", datetime(2026, 11, 20, 19, 0), datetime(2026, 11, 20, 21, 0),
                              total_viewers=500)
            order = Order("o1", "面膜", "护肤", Decimal("300"), Decimal("0"),
                          datetime(2026, 11, 20, 19, 20))
            result = write_report([order], [session], out)
            self.assertTrue(out.exists())
            self.assertIn("S1", out.read_text(encoding="utf-8"))
            self.assertEqual(result["S1"].gmv, Decimal("300"))


if __name__ == "__main__":
    unittest.main()
