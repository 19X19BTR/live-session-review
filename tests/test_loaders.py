#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CSV 读取的单元测试。"""
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from live_review.loaders import (  # noqa: E402
    CsvSchemaError, assign_sessions, load_orders, load_sessions, parse_money,
    parse_time, split_orders,
)
from live_review.models import Order, Session  # noqa: E402


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    """用 csv 模块写，保证含逗号的字段（如 "3,200"）会被正确加引号。"""
    import csv
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    return path


class TestParsers(unittest.TestCase):
    def test_时间格式兼容(self):
        self.assertEqual(parse_time("2026-11-20 19:00:00"), datetime(2026, 11, 20, 19, 0))
        self.assertEqual(parse_time("2026/11/20 19:00"), datetime(2026, 11, 20, 19, 0))
        self.assertEqual(parse_time("2026-11-20 19:00"), datetime(2026, 11, 20, 19, 0))
        self.assertEqual(parse_time("2026年11月20日 19:00"), datetime(2026, 11, 20, 19, 0))

    def test_空时间报错(self):
        with self.assertRaises(CsvSchemaError):
            parse_time("")

    def test_金额带符号和千分位(self):
        self.assertEqual(parse_money("¥1,299.50"), Decimal("1299.50"))
        self.assertEqual(parse_money("299元"), Decimal("299"))
        self.assertEqual(parse_money(""), Decimal("0"))

    def test_金额格式错误报错(self):
        with self.assertRaises(CsvSchemaError):
            parse_money("一百块")


class TestLoadOrders(unittest.TestCase):
    def test_标准列名(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "o.csv",
                ["订单号", "商品名称", "类目", "支付金额", "退款金额", "下单时间"],
                [["SO1", "面膜", "护肤", "89", "0", "2026-11-20 20:00:00"]],
            )
            orders = load_orders(path)
            self.assertEqual(len(orders), 1)
            self.assertEqual(orders[0].product, "面膜")
            self.assertEqual(orders[0].paid_amount, Decimal("89"))
            self.assertEqual(orders[0].net_amount, Decimal("89"))

    def test_别名列也能读(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "o.csv",
                ["订单编号", "sku_name", "category", "实付金额", "refund_amount", "支付时间"],
                [["A1", "精华", "护肤", "199", "199", "2026-11-21 21:30:00"]],
            )
            orders = load_orders(path)
            self.assertEqual(orders[0].refund_amount, Decimal("199"))
            self.assertEqual(orders[0].net_amount, Decimal("0"))

    def test_没有类目列时归为未分类(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "o.csv",
                ["订单号", "商品名称", "支付金额", "退款金额", "下单时间"],
                [["SO2", "洗发水", "69", "0", "2026-11-20 20:10:00"]],
            )
            self.assertEqual(load_orders(path)[0].category, "未分类")

    def test_缺列时报错并列出实际列名(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(Path(tmp) / "o.csv", ["订单号", "商品名称"],
                             [["SO3", "面膜"]])
            with self.assertRaises(CsvSchemaError) as ctx:
                load_orders(path)
            message = str(ctx.exception)
            self.assertIn("支付金额", message)
            self.assertIn("实际读到的列", message)

    def test_坏行带上行号(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "o.csv",
                ["订单号", "商品名称", "支付金额", "退款金额", "下单时间"],
                [["SO4", "面膜", "89", "0", "2026-11-20 20:00:00"],
                 ["SO5", "面膜", "89", "0", "不是时间"]],
            )
            with self.assertRaises(CsvSchemaError) as ctx:
                load_orders(path)
            self.assertIn("第 3 行", str(ctx.exception))

    def test_文件不存在(self):
        with self.assertRaises(CsvSchemaError):
            load_orders("/tmp/绝对不存在的文件.csv")


class TestLoadSessions(unittest.TestCase):
    def test_读取并按开播时间排序(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "s.csv",
                ["场次", "开播时间", "下播时间", "在线峰值", "累计观看人数", "新增粉丝"],
                [["B", "2026-11-21 19:30", "2026-11-21 23:30", "920", "2,800", "260"],
                 ["A", "2026-11-20 19:00", "2026-11-20 23:00", "850", "3,200", "210"]],
            )
            sessions = load_sessions(path)
            self.assertEqual([s.session_id for s in sessions], ["A", "B"])
            self.assertEqual(sessions[0].total_viewers, 3200)
            self.assertEqual(sessions[0].duration_minutes, 240)

    def test_下播早于开播报错(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "s.csv",
                ["场次", "开播时间", "下播时间"],
                [["A", "2026-11-20 23:00", "2026-11-20 19:00"]],
            )
            with self.assertRaises(CsvSchemaError) as ctx:
                load_sessions(path)
            self.assertIn("下播时间早于开播时间", str(ctx.exception))

    def test_没有场次号时用开始时间生成(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_csv(
                Path(tmp) / "s.csv",
                ["开播时间", "下播时间"],
                [["2026-11-20 19:00", "2026-11-20 21:00"]],
            )
            self.assertEqual(load_sessions(path)[0].session_id, "20261120-1900")


class TestAssignSessions(unittest.TestCase):
    def setUp(self):
        self.sessions = [
            Session("S1", datetime(2026, 11, 20, 19), datetime(2026, 11, 20, 23)),
            Session("S2", datetime(2026, 11, 21, 19), datetime(2026, 11, 21, 23)),
        ]

    def _order(self, when):
        return Order("o1", "面膜", "护肤", Decimal("89"), Decimal("0"), when)

    def test_区间内归场(self):
        order = self._order(datetime(2026, 11, 20, 20, 30))
        assign_sessions([order], self.sessions)
        self.assertEqual(order.session_id, "S1")

    def test_边界时间算本场(self):
        self.assertEqual(self._order(datetime(2026, 11, 20, 19, 0)).session_id, "")
        order = self._order(datetime(2026, 11, 20, 19, 0))
        assign_sessions([order], self.sessions)
        self.assertEqual(order.session_id, "S1")

    def test_场次外不归场(self):
        order = self._order(datetime(2026, 11, 20, 12, 0))
        assign_sessions([order], self.sessions)
        self.assertEqual(order.session_id, "")

    def test_split_返回已归场和未归场(self):
        inside = self._order(datetime(2026, 11, 21, 20, 0))
        outside = Order("o2", "精华", "护肤", Decimal("199"), Decimal("0"),
                        datetime(2026, 11, 25, 10, 0))
        assigned, unassigned = split_orders([inside, outside], self.sessions)
        self.assertEqual([o.order_id for o in assigned], ["o1"])
        self.assertEqual([o.order_id for o in unassigned], ["o2"])


if __name__ == "__main__":
    unittest.main()
