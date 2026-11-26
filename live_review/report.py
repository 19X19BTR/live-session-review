"""HTML 报告渲染：单文件自包含，不依赖任何外部 CDN，直接双击能看。"""
from __future__ import annotations

from decimal import Decimal
from html import escape
from pathlib import Path

from .metrics import build_all, diagnose
from .models import Diagnosis, SessionMetrics

CSS = """
:root { --bg:#f6f7f9; --card:#fff; --line:#e5e7eb; --text:#111827; --muted:#6b7280;
        --risk:#dc2626; --warn:#d97706; --good:#059669; --accent:#2563eb; }
* { box-sizing:border-box; }
body { margin:0; padding:32px 20px 64px; background:var(--bg); color:var(--text);
       font:14px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }
.wrap { max-width:1080px; margin:0 auto; }
h1 { font-size:24px; margin:0 0 6px; }
h2 { font-size:17px; margin:36px 0 12px; padding-left:10px; border-left:3px solid var(--accent); }
.sub { color:var(--muted); font-size:13px; }
.kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-top:20px; }
.kpi { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
.kpi .label { color:var(--muted); font-size:12px; }
.kpi .value { font-size:22px; font-weight:600; margin-top:4px; letter-spacing:-.5px; }
.kpi .note { color:var(--muted); font-size:11px; margin-top:2px; }
table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line);
        border-radius:10px; overflow:hidden; font-size:13px; }
th, td { padding:9px 12px; text-align:right; border-bottom:1px solid var(--line); }
th { background:#f9fafb; color:var(--muted); font-weight:500; font-size:12px; }
th:first-child, td:first-child { text-align:left; }
tr:last-child td { border-bottom:none; }
.bars { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; }
.bar-row { display:flex; align-items:center; gap:10px; margin-bottom:8px; }
.bar-row:last-child { margin-bottom:0; }
.bar-label { width:56px; color:var(--muted); font-size:12px; flex:0 0 auto; }
.bar-track { flex:1; background:#f3f4f6; border-radius:4px; height:16px; overflow:hidden; }
.bar-fill { height:100%; background:var(--accent); border-radius:4px; }
.bar-value { width:96px; text-align:right; font-size:12px; color:var(--muted); flex:0 0 auto; }
.diag { border:1px solid var(--line); border-left-width:4px; border-radius:8px; background:var(--card);
        padding:12px 16px; margin-bottom:10px; }
.diag.risk { border-left-color:var(--risk); }
.diag.warn { border-left-color:var(--warn); }
.diag.good { border-left-color:var(--good); }
.diag .title { font-weight:600; }
.diag .detail { color:var(--muted); font-size:13px; margin-top:3px; }
.diag .action { font-size:13px; margin-top:6px; }
.diag .action::before { content:"→ "; color:var(--accent); font-weight:600; }
.tag { display:inline-block; font-size:11px; padding:1px 7px; border-radius:999px; margin-right:6px;
       border:1px solid currentColor; }
.tag.risk { color:var(--risk); } .tag.warn { color:var(--warn); } .tag.good { color:var(--good); }
.session { background:var(--card); border:1px solid var(--line); border-radius:10px;
           padding:4px 16px 16px; margin-bottom:20px; }
footer { margin-top:40px; color:var(--muted); font-size:12px; text-align:center; }
"""

LEVEL_CN = {"risk": "风险", "warn": "注意", "good": "健康"}


def _money(value: Decimal | float) -> str:
    amount = float(value)
    if abs(amount) >= 10000:
        return f"{amount / 10000:,.2f} 万"
    return f"{amount:,.0f} 元"


def _kpi(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="note">{escape(note)}</div>' if note else ""
    return f'<div class="kpi"><div class="label">{escape(label)}</div><div class="value">{value}</div>{note_html}</div>'


def _kpis(metrics: SessionMetrics) -> str:
    return "".join([
        _kpi("GMV", _money(metrics.gmv)),
        _kpi("净成交", _money(metrics.net_gmv), f"退款 {_money(metrics.refund)}"),
        _kpi("订单数", f"{metrics.order_count}"),
        _kpi("客单价", f"{metrics.avg_order_value:,.0f} 元"),
        _kpi("UV 价值", f"{metrics.uv_value:.2f} 元", f"UV {metrics.session.total_viewers:,}"),
        _kpi("转化率", f"{metrics.conversion_rate:.2%}"),
        _kpi("退款率", f"{metrics.refund_rate:.1%}"),
        _kpi("时均 GMV", f"{metrics.gmv_per_hour:,.0f} 元/时", f"播 {metrics.session.duration_minutes} 分钟"),
    ])


def _hourly_bars(metrics: SessionMetrics) -> str:
    if not metrics.hourly_gmv:
        return '<p class="sub">没有可用的时段数据。</p>'
    peak = max(metrics.hourly_gmv.values())
    rows = []
    for hour, amount in metrics.hourly_gmv.items():
        width = float(amount / peak * 100) if peak else 0
        rows.append(
            f'<div class="bar-row"><div class="bar-label">{escape(hour)}</div>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%"></div></div>'
            f'<div class="bar-value">{_money(amount)}</div></div>'
        )
    return '<div class="bars">' + "".join(rows) + "</div>"


def _product_table(metrics: SessionMetrics, limit: int = 10) -> str:
    if not metrics.products:
        return '<p class="sub">本场没有归场订单。</p>'
    total = metrics.gmv or Decimal("1")
    head = ("<tr><th>商品</th><th>类目</th><th>订单</th><th>GMV</th>"
            "<th>退款</th><th>净成交</th><th>退款率</th><th>GMV 占比</th></tr>")
    rows = []
    for product in metrics.products[:limit]:
        rows.append(
            f"<tr><td>{escape(product.product)}</td><td>{escape(product.category)}</td>"
            f"<td>{product.orders}</td><td>{_money(product.gmv)}</td><td>{_money(product.refund)}</td>"
            f"<td>{_money(product.net_gmv)}</td><td>{product.refund_rate:.1%}</td>"
            f"<td>{float(product.gmv / total):.1%}</td></tr>"
        )
    return f"<table>{head}{''.join(rows)}</table>"


def _diag_block(items: list[Diagnosis]) -> str:
    if not items:
        return '<p class="sub">没有触发任何规则。</p>'
    blocks = []
    for item in items:
        blocks.append(
            f'<div class="diag {item.level}">'
            f'<span class="tag {item.level}">{LEVEL_CN.get(item.level, item.level)}</span>'
            f'<span class="title">{escape(item.title)}</span>'
            f'<div class="detail">{escape(item.detail)}</div>'
            f'<div class="action">{escape(item.action)}</div></div>'
        )
    return "".join(blocks)


def _compare_table(all_metrics: list[SessionMetrics]) -> str:
    if len(all_metrics) < 2:
        return '<p class="sub">只导入了一场，没法横向对比。多导几场就能看趋势。</p>'
    head = ("<tr><th>场次</th><th>开播</th><th>时长</th><th>GMV</th><th>净成交</th>"
            "<th>客单价</th><th>UV 价值</th><th>退款率</th><th>时均 GMV</th></tr>")
    rows = []
    for metrics in all_metrics:
        session = metrics.session
        rows.append(
            f"<tr><td>{escape(session.session_id)}</td>"
            f"<td>{session.started_at:%m-%d %H:%M}</td>"
            f"<td>{session.duration_minutes} 分</td>"
            f"<td>{_money(metrics.gmv)}</td><td>{_money(metrics.net_gmv)}</td>"
            f"<td>{metrics.avg_order_value:,.0f}</td><td>{metrics.uv_value:.2f}</td>"
            f"<td>{metrics.refund_rate:.1%}</td><td>{metrics.gmv_per_hour:,.0f}</td></tr>"
        )
    return f"<table>{head}{''.join(rows)}</table>"


def render_html(all_metrics: list[SessionMetrics]) -> str:
    """生成完整 HTML 报告。"""
    if not all_metrics:
        return "<html><body><p>没有数据。</p></body></html>"

    peers = [m.gmv_per_hour for m in all_metrics if m.gmv_per_hour > 0]
    peer_avg = sum(peers) / len(peers) if len(peers) > 1 else None

    parts: list[str] = []
    for index, metrics in enumerate(all_metrics):
        session = metrics.session
        parts.append('<div class="session">')
        parts.append(f'<h2>{escape(session.session_id)}　'
                     f'<span class="sub">{session.started_at:%Y-%m-%d %H:%M} – '
                     f'{session.ended_at:%H:%M}（{session.duration_minutes} 分钟，'
                     f'峰值在线 {session.peak_online:,}）</span></h2>')
        parts.append(f"<div class=\"kpis\">{_kpis(metrics)}</div>")
        parts.append("<h2>时段分布</h2>")
        parts.append(_hourly_bars(metrics))
        parts.append("<h2>货盘明细（Top 10）</h2>")
        parts.append(_product_table(metrics))
        parts.append("<h2>诊断结论</h2>")
        parts.append(_diag_block(diagnose(metrics, peer_avg_gmv_per_hour=peer_avg)))
        parts.append("</div>")

    # 只有一场时也给出这段，明确告诉用户为什么没有对比——比留白好
    compare = f"<h2>场次横向对比</h2>{_compare_table(all_metrics)}"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>直播场次复盘报告</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>直播场次复盘报告</h1>
<p class="sub">共 {len(all_metrics)} 场 · 由 live-session-review 生成</p>
{compare}
{''.join(parts)}
<footer>live-session-review · 指标口径见 README</footer>
</div></body></html>
"""


def write_report(orders, sessions, out_path: str | Path) -> dict[str, SessionMetrics]:
    """一步到位：聚合 → 渲染 → 落盘，返回聚合结果方便 CLI 打印摘要。"""
    from .loaders import split_orders

    assigned, _ = split_orders(list(orders), list(sessions))
    metrics_map = build_all(assigned, sessions)
    ordered_metrics = [metrics_map[s.session_id] for s in sessions]

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(ordered_metrics), encoding="utf-8")
    return metrics_map
