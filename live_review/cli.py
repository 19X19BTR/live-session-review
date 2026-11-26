"""命令行入口：

    python -m live_review --orders examples/orders.csv --sessions examples/sessions.csv --out report.html
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from .loaders import CsvSchemaError, load_orders, load_sessions, split_orders
from .metrics import build_all, diagnose
from .report import write_report


def _json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"无法序列化 {type(value)}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="live_review",
        description="直播场次复盘：读订单与场次 CSV，输出指标、诊断结论和 HTML 报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  python -m live_review --orders orders.csv --sessions sessions.csv
  python -m live_review -o orders.csv -s sessions.csv --out out/report.html --json
""",
    )
    parser.add_argument("-o", "--orders", required=True, help="订单明细 CSV")
    parser.add_argument("-s", "--sessions", required=True, help="直播场次 CSV")
    parser.add_argument("--out", default="report.html", help="HTML 报告输出路径（默认 report.html）")
    parser.add_argument("--json", action="store_true", help="额外把汇总指标打印成 JSON")
    parser.add_argument("--top", type=int, default=5, help="诊断后在终端显示 Top N 商品（默认 5）")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        orders = load_orders(args.orders)
        sessions = load_sessions(args.sessions)
    except CsvSchemaError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    assigned, unassigned = split_orders(orders, sessions)
    if not sessions:
        print("✗ 场次文件里没有任何一行", file=sys.stderr)
        return 1

    metrics_map = write_report(assigned, sessions, args.out)
    all_metrics = [metrics_map[s.session_id] for s in sessions]
    peers = [m.gmv_per_hour for m in all_metrics if m.gmv_per_hour > 0]
    peer_avg = sum(peers) / len(peers) if len(peers) > 1 else None

    print(f"✓ 解析订单 {len(orders)} 条，场次 {len(sessions)} 场")
    if unassigned:
        print(f"  其中 {len(unassigned)} 条订单不在任何场次时间段内（自然流量单，已排除）")

    for metrics in all_metrics:
        session = metrics.session
        print(f"\n=== {session.session_id}　{session.started_at:%m-%d %H:%M} 开播，"
              f"{session.duration_minutes} 分钟")
        print(f"  GMV {metrics.gmv:,.0f} 元 | 净成交 {metrics.net_gmv:,.0f} 元 | "
              f"订单 {metrics.order_count} | 客单价 {metrics.avg_order_value:,.0f} 元")
        print(f"  UV {session.total_viewers:,} | UV 价值 {metrics.uv_value:.2f} 元 | "
              f"转化率 {metrics.conversion_rate:.2%} | 退款率 {metrics.refund_rate:.1%}")
        print(f"  时均 GMV {metrics.gmv_per_hour:,.0f} 元/时 | 峰值时段 {metrics.peak_hour}")
        if metrics.products:
            print(f"  Top {min(args.top, len(metrics.products))} 商品：")
            for product in metrics.products[:args.top]:
                print(f"    · {product.product}（{product.category}）"
                      f" {product.gmv:,.0f} 元 / {product.orders} 单"
                      f" 占比 {float(product.gmv / (metrics.gmv or Decimal(1))):.1%}")
        print("  诊断：")
        for item in diagnose(metrics, peer_avg_gmv_per_hour=peer_avg):
            mark = {"risk": "✗", "warn": "!", "good": "✓"}.get(item.level, "·")
            print(f"    {mark} {item.title} —— {item.action}")

    print(f"\n✓ HTML 报告已生成：{Path(args.out).resolve()}")

    if args.json:
        payload = {
            "sessions": [
                {
                    "session_id": m.session.session_id,
                    "started_at": m.session.started_at.isoformat(),
                    "ended_at": m.session.ended_at.isoformat(),
                    "duration_minutes": m.session.duration_minutes,
                    "gmv": float(m.gmv),
                    "net_gmv": float(m.net_gmv),
                    "refund": float(m.refund),
                    "refund_rate": round(m.refund_rate, 4),
                    "orders": m.order_count,
                    "avg_order_value": round(m.avg_order_value, 2),
                    "uv_value": round(m.uv_value, 2),
                    "conversion_rate": round(m.conversion_rate, 4),
                    "gmv_per_hour": round(m.gmv_per_hour, 2),
                    "top_product_share": round(m.top_product_share, 4),
                    "peak_hour": m.peak_hour,
                }
                for m in all_metrics
            ],
            "unassigned_orders": len(unassigned),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default))
    return 0


if __name__ == "__main__":
    sys.exit(main())
