#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
云端版宽基估值监控（供 GitHub Actions 运行，自包含）

流程：联网抓估值 → 算档位 → 读快照对比 → 生成 HTML 报告(index.html) →
      推送 PushPlus 到微信 → 更新快照（由 workflow 提交回仓库）

环境变量：
    PUSHPLUS_TOKEN  必填，PushPlus 的 token
    PAGES_URL       可选，GitHub Pages 报告主页地址，写进推送正文
"""

import json
import os
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone, timedelta

API_URL = "https://danjuanfunds.com/djapi/index_eva/dj"
PUSHPLUS_URL = "http://www.pushplus.plus/send"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT = os.path.join(BASE_DIR, "估值快照.json")
REPORT_DIR = os.path.join(BASE_DIR, "reports")

TARGETS = [
    ("SH000016", "上证50"), ("SH000300", "沪深300"), ("SH000905", "中证500"),
    ("SH000852", "中证1000"), ("SZ399006", "创业板指"), ("SH000688", "科创50"),
    ("SZ399001", "深证成指"), (None, "上证指数"), (None, "北证50"), (None, "中小100"),
]
TIERS = [(20, "低估"), (40, "偏低"), (60, "居中"), (80, "偏高"), (100, "高估")]
TIER_COLORS = {"低估": "#16a34a", "偏低": "#65a30d", "居中": "#ca8a04",
               "偏高": "#ea580c", "高估": "#dc2626", "无数据": "#94a3b8"}
TIER_ORDER = ["低估", "偏低", "居中", "偏高", "高估", "无数据"]
CN_TZ = timezone(timedelta(hours=8))


def tier_of(pct):
    if pct is None:
        return "无数据"
    for upper, name in TIERS:
        if pct < upper:
            return name
    return "高估"


def fmt(v, suffix=""):
    return "—" if v is None else ("%s%s" % (v, suffix))


def http_post(url, data, timeout=20):
    body = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=body,
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def fetch_items():
    req = urllib.request.Request(API_URL,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://danjuanfunds.com/"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("result_code") != 0:
        raise RuntimeError("接口异常 result_code=%s" % payload.get("result_code"))
    return {it["index_code"]: it for it in payload["data"]["items"]}


def build_snapshot(code_map):
    snap = {}
    for code, name in TARGETS:
        item = code_map.get(code) if code else None
        if not item:
            snap[name] = {"tier": "无数据", "pe_pct": None, "pe": None,
                          "pb": None, "pb_pct": None, "date": None, "code": code}
            continue
        pct = round(item["pe_percentile"] * 100, 2)
        snap[name] = {"tier": tier_of(pct), "pe_pct": pct, "pe": item.get("pe"),
                      "pb": item.get("pb"),
                      "pb_pct": round(item["pb_percentile"] * 100, 2) if item.get("pb_percentile") is not None else None,
                      "date": item.get("date"), "code": code}
    return snap


def load_prev():
    try:
        with open(SNAPSHOT, "r", encoding="utf-8") as f:
            return json.load(f).get("indices", {})
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return None


def save_snapshot(snap):
    with open(SNAPSHOT, "w", encoding="utf-8") as f:
        json.dump({"updated_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S %z"),
                   "source": API_URL, "indices": snap}, f, ensure_ascii=False, indent=2)


def compute_changes(snap, prev):
    changes = []
    if prev:
        for _code, name in TARGETS:
            cur, old = snap[name]["tier"], prev.get(name, {}).get("tier")
            if old and old != "无数据" and cur != "无数据" and cur != old:
                changes.append((name, old, cur, prev[name].get("pe_pct"), snap[name]["pe_pct"]))
    return changes


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>宽基估值监控日报 __DATE__</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#f4f6f9;color:#1e293b;line-height:1.6;padding:20px 12px 48px}
.wrap{max-width:900px;margin:0 auto}
header{background:linear-gradient(135deg,#1e3a5f,#2563eb);color:#fff;border-radius:16px;padding:26px 28px;box-shadow:0 6px 20px rgba(30,58,95,.18)}
header h1{font-size:24px;font-weight:700}.meta{margin-top:8px;font-size:13px;opacity:.85}
section{background:#fff;border-radius:14px;padding:22px 24px;margin-top:18px;box-shadow:0 2px 10px rgba(15,23,42,.05)}
.sec-t{font-size:16px;font-weight:700;margin-bottom:14px;color:#0f172a;border-left:4px solid #2563eb;padding-left:10px}
.card{border-radius:12px;padding:18px 20px}.card.alert{background:#fef2f2;border:1px solid #fecaca}.card.ok{background:#f0fdf4;border:1px solid #bbf7d0}.card.calm{background:#eff6ff;border:1px solid #bfdbfe}
.card-t{font-size:17px;font-weight:700;margin-bottom:8px}.card.alert .card-t{color:#b91c1c}.card.ok .card-t{color:#15803d}.card.calm .card-t{color:#1d4ed8}
.card-d{font-size:14px;color:#475569}.card ul{margin:6px 0 0;padding-left:20px}.card li{font-size:14px;margin:4px 0}.pct{color:#64748b;font-size:13px;margin-left:6px}
.stats{display:flex;flex-wrap:wrap;gap:10px}.stat{flex:1;min-width:90px;text-align:center;background:#f8fafc;border-radius:10px;padding:12px 8px;border:1px solid #eef2f7}
.stat-n{font-size:26px;font-weight:800;line-height:1.1}.stat-l{font-size:12px;color:#64748b;margin-top:4px}
.bar-row{display:flex;align-items:center;margin:11px 0}.bar-name{width:78px;flex:0 0 78px;font-size:13px;color:#334155;font-weight:600}
.bar-track{flex:1;height:20px;background:#f1f5f9;border-radius:4px;position:relative;overflow:hidden}.bar-fill{height:100%;border-radius:4px}
.bar-mark{position:absolute;top:0;bottom:0;width:1px;background:#cbd5e1}.bar-val{width:54px;flex:0 0 54px;text-align:right;font-size:13px;font-weight:700}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:9px 8px;text-align:center;border-bottom:1px solid #eef2f7}
th{background:#f8fafc;color:#475569;font-weight:600}td.nm{text-align:left;font-weight:600;color:#0f172a}tr:hover td{background:#fafcff}
.badge{display:inline-block;color:#fff;font-size:12px;font-weight:600;padding:2px 10px;border-radius:999px}.delta{font-size:12px;font-weight:600}
.note{font-size:12px;color:#64748b;line-height:1.8}
footer{margin-top:18px;font-size:11px;color:#94a3b8;text-align:center;padding:0 12px}
</style></head><body><div class="wrap">
<header><h1>宽基估值监控日报</h1><div class="meta">数据日期 __DATE__ ｜ 数据源：蛋卷基金公开估值接口 ｜ 口径：PE 历史分位</div></header>
<section><div class="sec-t">结论速览</div>__TLDR__</section>
<section><div class="sec-t">估值档位分布</div><div class="stats">__DIST__</div></section>
<section><div class="sec-t">各宽基 PE 历史分位</div><div>__BARS__</div>
<div class="note" style="margin-top:10px">竖线为 20/40/60/80% 档位分界；红=高估、绿=低估。灰条表示该源暂无数据。</div></section>
<section><div class="sec-t">10 只宽基估值明细</div>
<table><thead><tr><th>指数</th><th>PE</th><th>PE分位</th><th>PB</th><th>PB分位</th><th>估值档位</th><th>较上次</th></tr></thead><tbody>__TABLE__</tbody></table>
<div class="note" style="margin-top:12px">档位口径：PE 历史分位 &lt;20% 低估 / 20–40% 偏低 / 40–60% 居中 / 60–80% 偏高 / ≥80% 高估。<br>
上证指数、北证50、中小100 数据源暂未提供估值，标注为「无数据」，不参与跨档判断。</div></section>
<footer>生成时间 __GENTIME__ ｜ 本页面由 GitHub Actions 自动生成<br>
免责声明：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。</footer>
</div></body></html>
"""


def render_html(snap, prev, data_date, changes, is_init=False):
    from collections import Counter
    if is_init:
        tldr = '<div class="card ok"><div class="card-t">📌 已建立初始基线</div><div class="card-d">首次运行，已记录当前档位作为对比基准，本次不触发跨档提醒。</div></div>'
    elif changes:
        items = "".join('<li><b>%s</b>：%s → <b style="color:%s">%s</b><span class="pct">PE分位 %s%% → %s%%</span></li>' %
                        (n, o, TIER_COLORS.get(c, "#334155"), c, fmt(op), fmt(np))
                        for n, o, c, op, np in changes)
        tldr = '<div class="card alert"><div class="card-t">⚠️ %d 只发生估值跨档</div><ul>%s</ul></div>' % (len(changes), items)
    else:
        tldr = '<div class="card calm"><div class="card-t">✅ 无跨档变更</div><div class="card-d">10 只宽基估值档位与上次快照一致，无需操作。</div></div>'

    cnt = Counter(d["tier"] for d in snap.values())
    dist = "".join('<div class="stat"><div class="stat-n" style="color:%s">%d</div><div class="stat-l">%s</div></div>' %
                   (TIER_COLORS[t], cnt.get(t, 0), t) for t in TIER_ORDER)

    rows_html, bars_html = [], []
    for _code, name in TARGETS:
        d = snap[name]
        delta = "—"
        if prev and not is_init:
            old = prev.get(name, {}).get("tier")
            if old and old != d["tier"]:
                delta = '<span class="delta" style="color:%s">%s → %s</span>' % (TIER_COLORS.get(d["tier"], "#334155"), old, d["tier"])
        badge = '<span class="badge" style="background:%s">%s</span>' % (TIER_COLORS.get(d["tier"], "#94a3b8"), d["tier"])
        rows_html.append('<tr><td class="nm">%s</td><td>%s</td><td>%s%%</td><td>%s</td><td>%s%%</td><td>%s</td><td>%s</td></tr>' %
                         (name, fmt(d["pe"]), fmt(d["pe_pct"]), fmt(d["pb"]), fmt(d["pb_pct"]), badge, delta))
        pct, color = d["pe_pct"], TIER_COLORS.get(d["tier"], "#94a3b8")
        if pct is None:
            fill, val = '<div class="bar-fill" style="width:100%;background:#e2e8f0"></div>', '<div class="bar-val" style="color:#94a3b8">—</div>'
        else:
            fill = '<div class="bar-fill" style="width:%.2f%%;background:%s"></div>' % (pct, color)
            val = '<div class="bar-val" style="color:%s">%.1f%%</div>' % (color, pct)
        marks = "".join('<div class="bar-mark" style="left:%d%%"></div>' % m for m in (20, 40, 60, 80))
        bars_html.append('<div class="bar-row"><div class="bar-name">%s</div><div class="bar-track">%s%s</div>%s</div>' %
                         (name, fill, marks, val))

    html = HTML_TEMPLATE
    for key, val in [("__DATE__", data_date), ("__TLDR__", tldr), ("__DIST__", dist),
                     ("__TABLE__", "".join(rows_html)), ("__BARS__", "".join(bars_html)),
                     ("__GENTIME__", datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M"))]:
        html = html.replace(key, val)
    return html


def render_digest(snap, prev, data_date, changes, is_init, pages_url):
    """PushPlus Markdown 正文（微信内显示）"""
    lines = ["## 宽基估值监控日报", "", "> 数据日期 %s ｜ PE 历史分位口径" % data_date, ""]
    if is_init:
        lines += ["**📌 已建立初始基线**", "首次运行，已记录当前档位作为对比基准。"]
    elif changes:
        lines.append("### ⚠️ %d 只发生估值跨档" % len(changes))
        for n, o, c, op, np in changes:
            lines.append("- **%s**：%s → **%s**（%s%% → %s%%）" % (n, o, c, fmt(op), fmt(np)))
    else:
        lines += ["### ✅ 无跨档变更", "10 只宽基估值档位与上次一致。"]
    lines += ["", "### 估值档位一览", "", "| 指数 | PE分位 | 档位 |", "|---|---|---|---|"]
    for _code, name in TARGETS:
        d = snap[name]
        lines.append("| %s | %s%% | %s |" % (name, fmt(d["pe_pct"]), d["tier"]))
    if pages_url:
        lines += ["", "[📊 查看网页版报告（精美排版）](%s)" % pages_url]
    lines += ["", "---", "*仅供参考，不构成投资建议。市场有风险，投资需谨慎。*"]
    return "\n".join(lines)


def push_wechat(token, title, markdown):
    if not token:
        print("[WARN] 未设置 PUSHPLUS_TOKEN，跳过微信推送")
        return False
    resp = http_post(PUSHPLUS_URL, {"token": token, "title": title,
                                    "content": markdown, "template": "markdown"})
    result = json.loads(resp)
    ok = result.get("code") == 200
    print("[PUSH] " + ("成功" if ok else "失败: %s" % result.get("msg")))
    return ok


def main():
    # 支持从本地文件读取接口原文（便于离线测试）；正常云端运行走联网抓取
    input_file = os.environ.get("INPUT_JSON", "")
    if input_file:
        with open(input_file, "r", encoding="utf-8") as f:
            payload = json.loads(f.read())
        code_map = {it["index_code"]: it for it in payload["data"]["items"]}
    else:
        code_map = fetch_items()
    snap = build_snapshot(code_map)
    prev = load_prev()
    dates = {d["date"] for d in snap.values() if d.get("date")}
    data_date = "/".join(sorted(dates)) if dates else datetime.now(CN_TZ).strftime("%m-%d")
    is_init = prev is None
    changes = compute_changes(snap, prev)

    os.makedirs(REPORT_DIR, exist_ok=True)
    # 固定文件名 index.html 供 GitHub Pages 直接访问；另存当日归档
    html = render_html(snap, prev, data_date, changes, is_init)
    with open(os.path.join(REPORT_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    day = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    with open(os.path.join(REPORT_DIR, "宽基估值-%s.html" % day), "w", encoding="utf-8") as f:
        f.write(html)

    save_snapshot(snap)

    title = "⚠️ 宽基估值跨档提醒" if changes else ("📌 宽基估值基线已建立" if is_init else "📊 宽基估值日报（无跨档）")
    digest = render_digest(snap, prev, data_date, changes, is_init, os.environ.get("PAGES_URL", "").rstrip("/"))
    push_wechat(os.environ.get("PUSHPLUS_TOKEN", ""), title, digest)
    print("[DONE] changes=%d, is_init=%s" % (len(changes), is_init))


if __name__ == "__main__":
    main()
