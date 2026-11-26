#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指标聚合与诊断规则的单元测试。"""
import sys
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from live_review.metrics import build_all, build_metrics, diagnose  # noqa: E402
from live_review.models import Order, Session, sku_count_for_80_percent  # noqa: E402


def make_session(sid="S1", start=None, minutes=120, uv=1000, peak=100, fans=10):
    start = start or datetime(2026, 11, 20, 19, 0)
    return Session(sid, start, start.replace(hour=start.hour) + __import__("datetime").timedelta(minutes=minutes),
                   peak_online=peak, total_viewers=uv, new_followers=fans)


def order(product, paid, refund=0, when=None, category="护肤", oid=None):
    return Order(oid or product, product, category, Decimal(str(paid)), Decimal(str(refund)),
                 when or datetime(2026, 11, 20, 19, 30))


class TestBuildMetrics(unittest.TestCase):
    def test_基础汇总(self):
        session = make_session(uv=1000)
        orders = [order("A", 100), order("A", 200), order("B", 300, refund=100)]
        m = build_metrics(session, orders)

        self.assertEqual(m.gmv, Decimal("600"))
        self.assertEqual(m.refund, Decimal("100"))
        self.assertEqual(m.net_gmv, Decimal("500"))
        self.assertEqual(m.order_count, 3)
        self.assertAlmostEqual(m.refund_rate, 100 / 600, places=4)
        self.assertAlmostEqual(m.avg_order_value, 200.0, places=2)
        self.assertAlmostEqual(m.uv_value, 0.5, places=2)
        self.assertAlmostEqual(m.conversion_rate, 0.003, places=4)

    def test_时均与时长(self):
        session = make_session(minutes=120)
        m = build_metrics(session, [order("A", 600)])
        self.assertEqual(session.duration_minutes, 120)
        self.assertAlmostEqual(m.gmv_per_hour, 300.0, places=2)

    def test_时段聚合(self):
        session = make_session(minutes=240)
        orders = [
            order("A", 100, when=datetime(2026, 11, 20, 19, 5)),
            order("A", 200, when=datetime(2026, 11, 20, 19, 50)),
            order("A", 300, when=datetime(2026, 11, 20, 21, 10)),
        ]
        m = build_metrics(session, orders)
        self.assertEqual(list(m.hourly_gmv), ["19:00", "21:00"])
        self.assertEqual(m.hourly_gmv["19:00"], Decimal("300"))
        self.assertEqual(m.peak_hour, "19:00")

    def test_商品统计与集中度(self):
        session = make_session()
        orders = [order("A", 700), order("B", 300)]
        m = build_metrics(session, orders)
        self.assertEqual([p.product for p in m.products], ["A", "B"])
        self.assertAlmostEqual(m.top_product_share, 0.7, places=2)
        self.assertEqual(m.products[0].orders, 1)

    def test_空订单不炸(self):
        m = build_metrics(make_session(uv=0), [])
        self.assertEqual(m.gmv, Decimal("0"))
        self.assertEqual(m.refund_rate, 0.0)
        self.assertEqual(m.avg_order_value, 0.0)
        self.assertEqual(m.uv_value, 0.0)
        self.assertEqual(m.gmv_per_hour, 0.0)
        self.assertEqual(m.peak_hour, "-")

    def test_build_all按场次分组(self):
        s1 = make_session("S1")
        s2 = make_session("S2", start=datetime(2026, 11, 21, 19, 0))
        orders = [order("A", 100), order("B", 200)]
        orders[0].session_id = "S1"
        orders[1].session_id = "S2"
        result = build_all(orders, [s1, s2])
        self.assertEqual(result["S1"].gmv, Decimal("100"))
        self.assertEqual(result["S2"].gmv, Decimal("200"))


class TestPareto(unittest.TestCase):
    def _products(self, amounts):
        from live_review.models import ProductStat
        return [ProductStat(f"P{i}", "类目", gmv=Decimal(str(a))) for i, a in enumerate(amounts)]

    def test_两个sku覆盖80(self):
        self.assertEqual(sku_count_for_80_percent(self._products([80, 15, 5])), 1)

    def test_需要多个sku(self):
        self.assertEqual(sku_count_for_80_percent(self._products([30, 30, 20, 20])), 3)

    def test_空列表(self):
        self.assertEqual(sku_count_for_80_percent([]), 0)


class TestDiagnose(unittest.TestCase):
    def _metrics(self, paid, refund=0, uv=1000, products=None, hourly=None):
        products = products or [("A", paid)]
        orders, oid = [], 0
        for name, amount in products:
            oid += 1
            orders.append(order(name, amount, when=datetime(2026, 11, 20, 19, 10 + oid), oid=f"o{oid}"))
        if refund:
            orders.append(order("A", 0, refund=refund, oid="refund"))
        m = build_metrics(make_session(uv=uv), orders)
        if hourly:
            m.hourly_gmv = {k: Decimal(str(v)) for k, v in hourly.items()}
        return m

    def test_退款率风险(self):
        m = self._metrics(1000, refund=350)
        levels = {d.level for d in diagnose(m)}
        self.assertIn("risk", levels)
        self.assertTrue(any("退款率" in d.title for d in diagnose(m)))

    def test_退款率健康(self):
        m = self._metrics(1000, refund=50)
        self.assertTrue(any(d.level == "good" and "退款率" in d.title for d in diagnose(m)))

    def test_单品集中度风险(self):
        m = self._metrics(0, products=[("A", 800), ("B", 200)])
        self.assertTrue(any(d.level == "risk" and "集中度" in d.title for d in diagnose(m)))

    def test_集中度高时不给帕累托正面结论(self):
        m = self._metrics(0, products=[("A", 800), ("B", 200)])
        titles = [d.title for d in diagnose(m)]
        self.assertFalse(any("SKU 贡献了 80%" in t for t in titles))

    def test_uv价值低(self):
        m = self._metrics(100, uv=1000)   # UV 价值 0.1
        self.assertTrue(any("UV 价值" in d.title for d in diagnose(m)))

    def test_转化率低(self):
        m = self._metrics(100, uv=100000)
        self.assertTrue(any("转化率" in d.title for d in diagnose(m)))

    def test_没有涨粉(self):
        session = make_session(uv=1000, fans=0)
        m = build_metrics(session, [order("A", 500)])
        self.assertTrue(any("涨粉" in d.title for d in diagnose(m)))

    def test_时段低谷(self):
        m = self._metrics(0, products=[("A", 1000)],
                          hourly={"19:00": 1000, "20:00": 50})
        self.assertTrue(any("时段" in d.title for d in diagnose(m)))

    def test_时均对比偏低(self):
        m = self._metrics(600)   # 2 小时 → 300 元/时
        items = diagnose(m, peer_avg_gmv_per_hour=1000)
        self.assertTrue(any("时均 GMV 比平均低" in d.title for d in items))

    def test_时均对比偏高(self):
        m = self._metrics(600)
        items = diagnose(m, peer_avg_gmv_per_hour=100)
        self.assertTrue(any("时均 GMV 比平均高" in d.title for d in items))

    def test_自定义阈值生效(self):
        m = self._metrics(1000, refund=100)   # 10%
        default = [d.level for d in diagnose(m)]
        strict = [d.level for d in diagnose(m, thresholds={"refund_rate_risk": 0.05, "refund_rate_warn": 0.03})]
        self.assertIn("good", default)
        self.assertIn("risk", strict)

    def test_结果按严重程度排序(self):
        m = self._metrics(0, products=[("A", 900), ("B", 100)], uv=100000)
        levels = [d.level for d in diagnose(m)]
        order_map = {"risk": 0, "warn": 1, "good": 2}
        self.assertEqual(levels, sorted(levels, key=lambda x: order_map[x]))


if __name__ == "__main__":
    unittest.main()
