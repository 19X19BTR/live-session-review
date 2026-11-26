"""CSV 读取：兼容不同平台导出的列名。

抖店、千川、飞书的导出列名各不相同，这里做别名映射，读不到必需列时给出人能看懂的报错。
"""
from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import Order, Session

# 每类字段可接受的列名（按顺序尝试，命中第一个就用）
ORDER_ALIASES = {
    "order_id": ["订单号", "订单编号", "order_id", "sub_order_no"],
    "product": ["商品名称", "商品", "product_name", "sku_name"],
    "category": ["类目", "商品类目", "category", "品类"],
    "paid_amount": ["支付金额", "实付金额", "成交金额", "paid_amount", "pay_amount"],
    "refund_amount": ["退款金额", "售后金额", "refund_amount"],
    "ordered_at": ["下单时间", "支付时间", "创建时间", "ordered_at", "created_at"],
}

SESSION_ALIASES = {
    "session_id": ["场次", "场次号", "session_id", "直播场次"],
    "started_at": ["开播时间", "开始时间", "started_at", "start_time"],
    "ended_at": ["下播时间", "结束时间", "ended_at", "end_time"],
    "peak_online": ["在线峰值", "峰值在线", "peak_online"],
    "total_viewers": ["累计观看", "累计观看人数", "观看人数", "total_viewers", "uv"],
    "new_followers": ["新增粉丝", "涨粉", "new_followers"],
}

TIME_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y年%m月%d日 %H:%M",
]


class CsvSchemaError(ValueError):
    """CSV 缺列或格式不对时抛这个，带修复建议。"""


def parse_time(raw: str) -> datetime:
    text = (raw or "").strip()
    if not text:
        raise CsvSchemaError("时间列有空值，无法归场")
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise CsvSchemaError(f"时间格式不支持：{text!r}（支持：{', '.join(TIME_FORMATS[:3])} 等）")


def parse_money(raw: str) -> Decimal:
    text = (raw or "").strip().replace("¥", "").replace(",", "").replace("元", "")
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise CsvSchemaError(f"金额格式不对：{raw!r}") from exc


def parse_int(raw: str) -> int:
    text = (raw or "").strip().replace(",", "")
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError as exc:
        raise CsvSchemaError(f"数字格式不对：{raw!r}") from exc


def _pick(header: list[str], aliases: list[str], required: bool = True) -> str | None:
    for alias in aliases:
        if alias in header:
            return alias
    if required:
        raise CsvSchemaError(
            f"缺少必需的列：{aliases[0]}（也接受：{', '.join(aliases[1:])}）\n"
            f"实际读到的列：{', '.join(header)}"
        )
    return None


def _read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    # utf-8-sig：Windows Excel 导出的 CSV 通常带 BOM
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = [row for row in reader]
        return list(reader.fieldnames or []), rows


def load_orders(path: str | Path) -> list[Order]:
    path = Path(path)
    if not path.exists():
        raise CsvSchemaError(f"找不到订单文件：{path}")
    header, rows = _read_rows(path)
    col = {key: _pick(header, aliases, required=key not in {"category"})
           for key, aliases in ORDER_ALIASES.items()}

    orders: list[Order] = []
    for line_no, row in enumerate(rows, start=2):
        try:
            category_col = col.get("category")
            orders.append(Order(
                order_id=(row.get(col["order_id"]) or "").strip() or f"row{line_no}",
                product=(row.get(col["product"]) or "未命名商品").strip(),
                category=(row.get(category_col) or "未分类").strip() if category_col else "未分类",
                paid_amount=parse_money(row.get(col["paid_amount"], "")),
                refund_amount=parse_money(row.get(col["refund_amount"], "")) if col["refund_amount"] else Decimal("0"),
                ordered_at=parse_time(row.get(col["ordered_at"], "")),
            ))
        except CsvSchemaError as exc:
            raise CsvSchemaError(f"订单文件第 {line_no} 行：{exc}") from exc
    return orders


def load_sessions(path: str | Path) -> list[Session]:
    path = Path(path)
    if not path.exists():
        raise CsvSchemaError(f"找不到场次文件：{path}")
    header, rows = _read_rows(path)
    col = {
        "session_id": _pick(header, SESSION_ALIASES["session_id"], required=False),
        "started_at": _pick(header, SESSION_ALIASES["started_at"]),
        "ended_at": _pick(header, SESSION_ALIASES["ended_at"]),
        "peak_online": _pick(header, SESSION_ALIASES["peak_online"], required=False),
        "total_viewers": _pick(header, SESSION_ALIASES["total_viewers"], required=False),
        "new_followers": _pick(header, SESSION_ALIASES["new_followers"], required=False),
    }

    sessions: list[Session] = []
    for line_no, row in enumerate(rows, start=2):
        try:
            started = parse_time(row.get(col["started_at"], ""))
            ended = parse_time(row.get(col["ended_at"], ""))
            if ended < started:
                raise CsvSchemaError("下播时间早于开播时间，检查这两列是否写反了")
            sid = (row.get(col["session_id"]) or "").strip() if col["session_id"] else ""
            sessions.append(Session(
                session_id=sid or started.strftime("%Y%m%d-%H%M"),
                started_at=started,
                ended_at=ended,
                peak_online=parse_int(row.get(col["peak_online"], "")) if col["peak_online"] else 0,
                total_viewers=parse_int(row.get(col["total_viewers"], "")) if col["total_viewers"] else 0,
                new_followers=parse_int(row.get(col["new_followers"], "")) if col["new_followers"] else 0,
            ))
        except CsvSchemaError as exc:
            raise CsvSchemaError(f"场次文件第 {line_no} 行：{exc}") from exc

    sessions.sort(key=lambda s: s.started_at)
    return sessions


def assign_sessions(orders: list[Order], sessions: list[Session]) -> list[Order]:
    """把订单按时间归到场次：落在某场 [开播, 下播] 区间内即归该场。

    不属于任何场次的订单直接丢弃（比如自然流量下的静默单），调用方可用
    `split_orders` 拿到未归场的部分自己处理。
    """
    for order in orders:
        for session in sessions:
            if session.started_at <= order.ordered_at <= session.ended_at:
                order.session_id = session.session_id
                break
    return orders


def split_orders(orders: list[Order], sessions: list[Session]) -> tuple[list[Order], list[Order]]:
    """返回 (已归场, 未归场)。"""
    assign_sessions(orders, sessions)
    assigned = [o for o in orders if o.session_id]
    unassigned = [o for o in orders if not o.session_id]
    return assigned, unassigned
