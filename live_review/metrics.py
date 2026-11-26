"""指标聚合与诊断规则。"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from .models import (
    Diagnosis, Order, ProductStat, Session, SessionMetrics, sku_count_for_80_percent,
)


def build_metrics(session: Session, orders: list[Order]) -> SessionMetrics:
    """把某场次下的订单聚合成完整指标。"""
    metrics = SessionMetrics(session=session, orders=list(orders))

    product_gmv: dict[tuple[str, str], list[Decimal]] = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    hourly: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

    for order in orders:
        metrics.gmv += order.paid_amount
        metrics.refund += order.refund_amount
        hourly[f"{order.ordered_at.hour:02d}:00"] += order.paid_amount
        bucket = product_gmv[(order.product, order.category)]
        bucket[0] += order.paid_amount
        bucket[1] += order.refund_amount

    metrics.order_count = len(orders)
    metrics.hourly_gmv = dict(sorted(hourly.items()))

    stats = [
        ProductStat(product=product, category=category, gmv=amounts[0], refund=amounts[1])
        for (product, category), amounts in product_gmv.items()
    ]
    # 统计每个商品的订单数
    counts: dict[str, int] = defaultdict(int)
    for order in orders:
        counts[order.product] += 1
    for stat in stats:
        stat.orders = counts[stat.product]

    metrics.products = sorted(stats, key=lambda p: p.gmv, reverse=True)
    return metrics


def build_all(orders: list[Order], sessions: list[Session]) -> dict[str, SessionMetrics]:
    """按场次号聚合，返回 {session_id: metrics}。"""
    grouped: dict[str, list[Order]] = defaultdict(list)
    for order in orders:
        if order.session_id:
            grouped[order.session_id].append(order)
    return {s.session_id: build_metrics(s, grouped.get(s.session_id, [])) for s in sessions}


# ---------------- 诊断规则 ----------------
# 阈值集中在这里，方便按自己账号的实际情况调
THRESHOLDS = {
    "refund_rate_risk": 0.30,       # 退款率超过 30% 视为风险
    "refund_rate_warn": 0.20,
    "top_product_risk": 0.60,       # 单品占 GMV 超过 60% 视为结构风险
    "top_product_warn": 0.45,
    "uv_value_low": 1.0,            # UV 价值低于 1 元
    "conversion_low": 0.01,         # 转化率低于 1%
    "hour_dip_ratio": 0.10,         # 某小时 GMV 低于全场峰值 10% 视为低谷
    "followers_flat": 0,            # 新增粉丝为 0
}


def diagnose(metrics: SessionMetrics, *, peer_avg_gmv_per_hour: float | None = None,
             thresholds: dict[str, float] | None = None) -> list[Diagnosis]:
    """按规则给出一场直播的诊断结论（按严重程度排序）。"""
    th = {**THRESHOLDS, **(thresholds or {})}
    out: list[Diagnosis] = []

    # 退款率
    if metrics.refund_rate >= th["refund_rate_risk"]:
        out.append(Diagnosis(
            "risk", f"退款率 {metrics.refund_rate:.1%} 偏高",
            f"本场 GMV {metrics.gmv:.0f} 元，退款 {metrics.refund:.0f} 元。",
            "先查退款原因分布（品质/发货/描述不符），再看这批货是不是话术讲过头了。",
        ))
    elif metrics.refund_rate >= th["refund_rate_warn"]:
        out.append(Diagnosis(
            "warn", f"退款率 {metrics.refund_rate:.1%} 略高",
            "高于 20% 的安全线，但还没到危险区。",
            "盯住 Top 单品的退款原因，别让结构性问题蔓延。",
        ))
    else:
        out.append(Diagnosis(
            "good", f"退款率 {metrics.refund_rate:.1%} 健康",
            "低于 20%，说明货品和话术匹配度不错。",
            "保持当前的讲品节奏，把高退款 SKU 的售后话术沉淀下来。",
        ))

    # 单品集中度
    if metrics.products:
        top = metrics.products[0]
        share = metrics.top_product_share
        if share >= th["top_product_risk"]:
            out.append(Diagnosis(
                "risk", f"单品集中度 {share:.0%}（{top.product}）",
                "一场直播的 GMV 押在一个商品上，这个品断货或降价就会崩。",
                "拆 2–3 个价格带的备选品，把过品节奏打散。",
            ))
        elif share >= th["top_product_warn"]:
            out.append(Diagnosis(
                "warn", f"单品集中度 {share:.0%}（{top.product}）",
                "偏集中，但还在可接受范围。",
                "下一个爆品开始测，避免单点依赖。",
            ))

    # UV 价值
    if metrics.session.total_viewers and metrics.uv_value < th["uv_value_low"]:
        out.append(Diagnosis(
            "warn", f"UV 价值 {metrics.uv_value:.2f} 元偏低",
            f"累计观看 {metrics.session.total_viewers} 人，净成交 {metrics.net_gmv:.0f} 元。",
            "要么是流量不精准，要么是承接没接住——先看进来的流量都卡在哪个讲解段。",
        ))

    # 转化率
    if metrics.session.total_viewers and metrics.conversion_rate < th["conversion_low"]:
        out.append(Diagnosis(
            "warn", f"转化率 {metrics.conversion_rate:.2%} 偏低",
            f"{metrics.session.total_viewers} 人看，只成交 {metrics.order_count} 单。",
            "检查开场钩子、限时机制和支付引导，尤其是第一个 5 分钟。",
        ))

    # 新增粉丝
    if metrics.session.new_followers <= th["followers_flat"] and metrics.gmv > 0:
        out.append(Diagnosis(
            "warn", "本场没有涨粉",
            "有成交但没沉淀粉丝，下一场还是从零买流量。",
            "在讲解里插 2 次关注引导，配合小福利做钩子。",
        ))

    # 时段低谷
    if metrics.hourly_gmv:
        peak = max(metrics.hourly_gmv.values())
        dips = [hour for hour, amount in metrics.hourly_gmv.items()
                if peak > 0 and amount / peak < th["hour_dip_ratio"]]
        if dips:
            out.append(Diagnosis(
                "warn", f"{len(dips)} 个时段几乎没成交",
                f"低谷时段：{', '.join(dips)}；峰值时段：{metrics.peak_hour}。",
                "低谷时段通常是助播/中控在撑，把主推品的重讲放到低谷里试一次。",
            ))

    # 时均 GMV 与同类场次对比
    if peer_avg_gmv_per_hour:
        delta = metrics.gmv_per_hour / peer_avg_gmv_per_hour - 1
        if delta <= -0.3:
            out.append(Diagnosis(
                "warn", f"时均 GMV 比平均低 {abs(delta):.0%}",
                f"本场 {metrics.gmv_per_hour:.0f} 元/小时，同类场次均值 {peer_avg_gmv_per_hour:.0f} 元/小时。",
                "对比这场的开播时间、流量来源和推流节奏，找出掉速的那个节点。",
            ))
        elif delta >= 0.3:
            out.append(Diagnosis(
                "good", f"时均 GMV 比平均高 {delta:.0%}",
                f"本场 {metrics.gmv_per_hour:.0f} 元/小时，值得复盘做对了什么。",
                "把这场的话术结构、过品顺序记下来，下一场复制。",
            ))

    # 帕累托健康度（只在头部不过度集中时才给正面结论，避免和上面的集中度告警打架）
    sku_80 = sku_count_for_80_percent(metrics.products)
    if metrics.products and sku_80 <= 3 and metrics.top_product_share < th["top_product_warn"]:
        out.append(Diagnosis(
            "good", f"{sku_80} 个 SKU 贡献了 80% GMV",
            "货盘结构健康，头部集中但不极端。",
            "头部品保持曝光，尾部品考虑换掉。",
        ))

    order_map = {"risk": 0, "warn": 1, "good": 2}
    return sorted(out, key=lambda d: order_map.get(d.level, 3))
