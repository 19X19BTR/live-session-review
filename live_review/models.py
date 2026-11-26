"""数据结构定义。

订单和场次都用 dataclass，字段名保持中文平台导出的语义，方便以后对接抖店/千川的列名。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass
class Order:
    """一条订单记录（只保留复盘需要的字段）。"""

    order_id: str
    product: str
    category: str
    paid_amount: Decimal          # 支付金额（元）
    refund_amount: Decimal        # 退款金额（元），无退款为 0
    ordered_at: datetime          # 下单时间
    session_id: str = ""          # 归属场次，可由时间自动匹配

    @property
    def net_amount(self) -> Decimal:
        """净成交额 = 支付 - 退款。"""
        return self.paid_amount - self.refund_amount

    @property
    def is_refunded(self) -> bool:
        return self.refund_amount > 0


@dataclass
class Session:
    """一场直播。"""

    session_id: str
    started_at: datetime
    ended_at: datetime
    peak_online: int = 0          # 在线峰值
    total_viewers: int = 0        # 累计观看人数（UV）
    new_followers: int = 0        # 新增粉丝

    @property
    def duration_minutes(self) -> int:
        return max(0, int((self.ended_at - self.started_at).total_seconds() // 60))


@dataclass
class ProductStat:
    """单个商品的复盘数据。"""

    product: str
    category: str
    orders: int = 0
    gmv: Decimal = Decimal("0")
    refund: Decimal = Decimal("0")

    @property
    def net_gmv(self) -> Decimal:
        return self.gmv - self.refund

    @property
    def refund_rate(self) -> float:
        return float(self.refund / self.gmv) if self.gmv else 0.0


@dataclass
class SessionMetrics:
    """一场直播的完整指标。"""

    session: Session
    orders: list[Order] = field(default_factory=list)
    gmv: Decimal = Decimal("0")
    refund: Decimal = Decimal("0")
    order_count: int = 0
    hourly_gmv: dict[str, Decimal] = field(default_factory=dict)   # "HH:00" -> GMV
    products: list[ProductStat] = field(default_factory=list)

    # ---- 派生指标 ----
    @property
    def net_gmv(self) -> Decimal:
        return self.gmv - self.refund

    @property
    def refund_rate(self) -> float:
        """退款率 = 退款金额 / GMV。"""
        return float(self.refund / self.gmv) if self.gmv else 0.0

    @property
    def avg_order_value(self) -> float:
        """客单价 = GMV / 订单数。"""
        return float(self.gmv / self.order_count) if self.order_count else 0.0

    @property
    def uv_value(self) -> float:
        """UV 价值 = 净成交额 / 累计观看人数。"""
        uv = self.session.total_viewers
        return float(self.net_gmv / uv) if uv else 0.0

    @property
    def conversion_rate(self) -> float:
        """转化率 = 订单数 / 累计观看人数。"""
        uv = self.session.total_viewers
        return self.order_count / uv if uv else 0.0

    @property
    def gmv_per_hour(self) -> float:
        """时均 GMV（元/小时）。"""
        minutes = self.session.duration_minutes
        return float(self.gmv) / (minutes / 60) if minutes else 0.0

    @property
    def top_product_share(self) -> float:
        """第一大单品占 GMV 的比例——集中度越高越危险。"""
        if not self.products or not self.gmv:
            return 0.0
        best = max(self.products, key=lambda p: p.gmv)
        return float(best.gmv / self.gmv)

    @property
    def peak_hour(self) -> str:
        """GMV 最高的时段。"""
        if not self.hourly_gmv:
            return "-"
        return max(self.hourly_gmv.items(), key=lambda kv: kv[1])[0]


@dataclass
class Diagnosis:
    """一条诊断结论。"""

    level: str        # "risk" | "warn" | "good"
    title: str
    detail: str
    action: str


def sku_count_for_80_percent(products: list[ProductStat]) -> int:
    """帕累托：贡献 80% GMV 需要多少个 SKU。"""
    if not products:
        return 0
    total = sum(p.gmv for p in products)
    if total <= 0:
        return 0
    acc = Decimal("0")
    for idx, product in enumerate(sorted(products, key=lambda p: p.gmv, reverse=True), 1):
        acc += product.gmv
        if acc / total >= Decimal("0.8"):
            return idx
    return len(products)
