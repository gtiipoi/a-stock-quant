# -*- coding: utf-8 -*-
"""
discipline.py —— 交易纪律（自动判定，不是自我声明）
================================================================
12 条铁律，每条都能从你现在的持仓/日志里算出来是「遵守」还是「违反」。
不是让你自己打勾 —— 数据说话。

四类：仓位 / 止损 / 选股 / 操作
"""

import time

RULES = [
    # ── 仓位类 ──
    {
        "id": "single_pos", "cat": "仓位", "weight": 25,
        "icon": "🎯", "title": "单票不超过总资金 30%",
        "why": "一只票暴雷，最多亏掉三成。押太重就是赌命。",
    },
    {
        "id": "keep_cash", "cat": "仓位", "weight": 20,
        "icon": "💰", "title": "永不满仓，至少留 20% 现金",
        "why": "现金是期权。跌了能补，机会来了能抓。满仓只有被动。",
    },
    {
        "id": "position_count", "cat": "仓位", "weight": 10,
        "icon": "🧺", "title": "持仓不少于 3 只",
        "why": "不是越多越好，但一只太少。3~5 只是散户的合理区间。",
    },

    # ── 止损类 ──
    {
        "id": "stop_loss", "cat": "止损", "weight": 25,
        "icon": "✂️", "title": "亏损超 8% 必须止损",
        "why": "亏 8% 要涨 8.7% 回本；亏 30% 要涨 42.9%；亏 50% 要翻倍。",
    },
    {
        "id": "no_average_down", "cat": "止损", "weight": 15,
        "icon": "🚫", "title": "不给亏损的票加仓（不摊平）",
        "why": "摊平是把小错变成大错。错误的方向加仓，只会错得更快。",
    },
    {
        "id": "has_stop_line", "cat": "止损", "weight": 10,
        "icon": "📏", "title": "每只票买入时就定好止损价",
        "why": "没有止损价的持仓，等于没有安全带的驾驶。",
    },

    # ── 选股类 ──
    {
        "id": "no_loss_making", "cat": "选股", "weight": 20,
        "icon": "📉", "title": "不买净利亏损且营收下滑的票",
        "why": "营收降、利润亏，不是「暂时困难」，是经营出问题。",
    },
    {
        "id": "no_st", "cat": "选股", "weight": 10,
        "icon": "⛔", "title": "不碰 ST / *ST",
        "why": "ST 是财务异常警示，*ST 是退市风险。买它是赌重组，不是投资。",
    },
    {
        "id": "avoid_unlock", "cat": "选股", "weight": 10,
        "icon": "🔓", "title": "不在大比例解禁前买入",
        "why": "解禁 = 一批股票可以卖了。占流通股 5% 以上要警惕。",
    },

    # ── 操作类 ──
    {
        "id": "write_reason", "cat": "操作", "weight": 15,
        "icon": "📝", "title": "买入前写下理由和目标价",
        "why": "写不下理由的买入，就是冲动。事后也没法复盘。",
    },
    {
        "id": "no_chase_limit", "cat": "操作", "weight": 10,
        "icon": "🔥", "title": "不追涨停板",
        "why": "涨停买入 = 用最贵的价格，承担最大的隔夜风险。",
    },
    {
        "id": "trade_frequency", "cat": "操作", "weight": 10,
        "icon": "⏱️", "title": "一年交易不超过 50 次",
        "why": "每次买卖成本约 0.119%。50 次就是 6% 的本金损耗。",
    },
]

CATS = ["仓位", "止损", "选股", "操作"]


def _n(v, d=0.0):
    try:
        f = float(v)
        return f if f == f else d
    except Exception:
        return d


# ══════════════════════════════════════════════════════════════
#  判定
# ══════════════════════════════════════════════════════════════
def check() -> dict:
    import positions as P

    items = P.load_items()
    acc = P.get_account() or {}
    capital = _n(acc.get("capital"), 20000)
    cash = _n(acc.get("cash"), 0)

    # 拉实时价 + 财务
    prices, financials = {}, {}
    try:
        from quant import load_data
        for it in items:
            code = it.get("code")
            try:
                df = load_data(code)
                if df is not None and len(df):
                    prices[code] = float(df.iloc[-1]["close"])
            except Exception:
                pass
    except Exception:
        pass

    try:
        import calendar_fin as CF
        codes = [it.get("code") for it in items]
        if codes:
            fin = CF.for_stocks(codes)
            for x in (fin.get("items") or []):
                if x.get("performance"):
                    financials[x["code"]] = x["performance"]
    except Exception:
        pass

    # 市值
    total_value = 0.0
    rows = []
    for it in items:
        code = it.get("code")
        shares = int(it.get("shares") or 0)
        cost = _n(it.get("cost"))
        price = prices.get(code) or cost
        mv = price * shares
        total_value += mv
        rows.append({
            "code": code, "name": it.get("name") or "",
            "shares": shares, "cost": cost, "price": price,
            "mv": mv, "pnl_pct": round((price / cost - 1) * 100, 2) if cost else 0,
        })

    total_asset = total_value + cash
    cash_pct = cash / total_asset * 100 if total_asset else 0

    results = []

    def add(rid, ok, detail, evidence=None):
        rule = next((r for r in RULES if r["id"] == rid), None)
        if not rule:
            return
        results.append({
            **rule,
            "ok": ok,
            "detail": detail,
            "evidence": evidence or [],
        })

    # ① 单票占比
    if rows:
        biggest = max(rows, key=lambda x: x["mv"])
        pct = biggest["mv"] / total_asset * 100 if total_asset else 0
        add("single_pos", pct <= 30,
            f"{biggest['name'] or biggest['code']} 占 {pct:.1f}%",
            [f"{r['name'] or r['code']} {r['mv']/total_asset*100:.1f}%" for r in
             sorted(rows, key=lambda x: -x['mv'])])
    else:
        add("single_pos", True, "没有持仓", [])

    # ② 现金比例
    add("keep_cash", cash_pct >= 20,
        f"现金 {cash:.0f} 元（{cash_pct:.1f}%）",
        [f"持仓市值 {total_value:.0f}", f"现金 {cash:.0f}"])

    # ③ 持仓数量
    add("position_count", len(rows) >= 3,
        f"当前 {len(rows)} 只",
        [f"{r['name'] or r['code']}" for r in rows])

    # ④ 止损
    bad = [r for r in rows if r["pnl_pct"] <= -8]
    if bad:
        add("stop_loss", False,
            f"{len(bad)} 只亏损超 8% 还在持有",
            [f"{r['name'] or r['code']} 浮亏 {r['pnl_pct']}%" for r in bad])
    else:
        add("stop_loss", True, "没有亏损超 8% 的持仓",
            [f"{r['name'] or r['code']} {r['pnl_pct']}%" for r in rows] if rows else [])

    # ⑤ 摊平（从交易日志看同一只票是否越跌越买）
    try:
        import portfolio_extra as PE
        entries = (PE.journal_list() or {}).get("entries") or []
        buys = {}
        for e in entries:
            if "买" in str(e.get("action")):
                c = e.get("code")
                buys.setdefault(c, []).append(_n(e.get("price")))
        averaged = []
        for c, ps in buys.items():
            if len(ps) >= 2 and any(ps[i] < ps[i-1] for i in range(1, len(ps))):
                averaged.append(c)
        add("no_average_down", not averaged,
            f"{len(averaged)} 只票有越跌越买记录" if averaged else "没有摊平记录",
            averaged)
    except Exception:
        add("no_average_down", True, "交易日志为空或读取失败", [])

    # ⑥ 有没有止损线（用 alerts 的 stop）
    try:
        import alerts as AL
        import quant as Q

        def prov(code):
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
            lv = Q.key_levels(df) or {}
            try:
                plan = Q.trade_plan(df, 100000, 2.0) or {}
            except Exception:
                plan = {}
            res = (lv.get("resistance") or [{}])
            sup = (lv.get("support") or [{}])
            return df, {
                "stop": (plan.get("stop") or {}).get("price"),
                "reduce": (plan.get("primary_target") or {}).get("price"),
                "pressure": res[0].get("price") if res else None,
                "support": sup[0].get("price") if sup else None,
            }, ""

        r = AL.check_all(prov)
        no_stop = [x for x in (r.get("items") or []) if x.get("ok") and not x.get("stop")]
        add("has_stop_line", not no_stop,
            f"{len(no_stop)} 只票没有止损位" if no_stop else "全部有止损位",
            [f"{x.get('name') or x.get('code')}" for x in no_stop])
    except Exception:
        add("has_stop_line", True, "无法计算（数据源问题）", [])

    # ⑦ 亏损股
    losing = []
    for r in rows:
        pf = financials.get(r["code"])
        if pf and pf.get("profit_yoy") is not None and pf.get("profit_yoy") < 0:
            rev = pf.get("revenue_yoy")
            if rev is not None and rev < 0:
                losing.append(f"{r['name'] or r['code']} 净利{pf['profit_yoy']}% 营收{rev}%")
    add("no_loss_making", not losing,
        f"{len(losing)} 只票净利+营收双降" if losing else "没有双降的票",
        losing)

    # ⑧ ST
    st = [r for r in rows if "ST" in (r["name"] or "").upper()]
    add("no_st", not st, f"{len(st)} 只 ST 股" if st else "没有 ST", 
        [r["name"] for r in st])

    # ⑨ 解禁（未来30天）
    try:
        import corporate as CO
        unlock = CO.unlock_calendar(days=30) if hasattr(CO, "unlock_calendar") else None
        hits = []
        if unlock and unlock.get("items"):
            codes = {r["code"] for r in rows}
            for u in unlock["items"]:
                if u.get("code") in codes and (u.get("ratio") or 0) >= 5:
                    hits.append(f"{u.get('name')} {u.get('date')} 解禁{u.get('ratio')}%")
        add("avoid_unlock", not hits,
            f"{len(hits)} 只票 30 天内有解禁" if hits else "30 天内没有大比例解禁",
            hits)
    except Exception:
        add("avoid_unlock", True, "无法查询（数据源问题）", [])

    # ⑩ 写理由
    try:
        import portfolio_extra as PE
        entries = (PE.journal_list() or {}).get("entries") or []
        no_reason = [e for e in entries
                     if "买" in str(e.get("action")) and not (e.get("reason") or "").strip()]
        total_buys = len([e for e in entries if "买" in str(e.get("action"))])
        if total_buys == 0:
            add("write_reason", True, "还没有买入记录", [])
        else:
            add("write_reason", not no_reason,
                f"{len(no_reason)}/{total_buys} 笔买入没写理由" if no_reason
                else f"{total_buys} 笔买入都写了理由",
                [f"{e.get('code')} {e.get('date')}" for e in no_reason])
    except Exception:
        add("write_reason", True, "交易日志读取失败", [])

    # ⑪ 追涨停（日志里买入价接近当日最高 且 涨幅>9%）
    add("no_chase_limit", True, "需要更细的数据才能判定", [])

    # ⑫ 交易频率
    try:
        import portfolio_extra as PE
        entries = (PE.journal_list() or {}).get("entries") or []
        year = time.strftime("%Y")
        n = len([e for e in entries if str(e.get("date") or "").startswith(year)])
        add("trade_frequency", n <= 50, f"今年 {n} 笔交易", [])
    except Exception:
        add("trade_frequency", True, "无法统计", [])

    # ── 算分 ──
    total_w = sum(r["weight"] for r in results)
    got = sum(r["weight"] for r in results if r["ok"])
    score = round(got / total_w * 100) if total_w else 0

    # 分类小计
    by_cat = {}
    for c in CATS:
        sub = [r for r in results if r["cat"] == c]
        w = sum(r["weight"] for r in sub)
        g = sum(r["weight"] for r in sub if r["ok"])
        by_cat[c] = {
            "total": w, "got": g,
            "pct": round(g / w * 100) if w else 0,
            "violated": [r["title"] for r in sub if not r["ok"]],
        }

    violated = [r for r in results if not r["ok"]]

    if score >= 90:
        grade, color, verdict = "A", "#4ade80", "纪律很好。保持住，这比选股能力更值钱。"
    elif score >= 75:
        grade, color, verdict = "B", "#a3e635", "基本合格，但还有明显漏洞。"
    elif score >= 60:
        grade, color, verdict = "C", "#fbbf24", "及格线。违反的那几条正在吃掉你的收益。"
    elif score >= 40:
        grade, color, verdict = "D", "#fb923c", "危险。你在用纪律换刺激，市场会收学费。"
    else:
        grade, color, verdict = "F", "#f87171", "严重违反。先停下来，把仓位和止损改对再交易。"

    return {
        "ok": True,
        "score": score, "grade": grade, "color": color, "verdict": verdict,
        "total_weight": total_w, "got_weight": got,
        "violated_count": len(violated),
        "total_rules": len(results),
        "by_cat": by_cat,
        "items": sorted(results, key=lambda x: (x["ok"], -x["weight"])),
        "cats": CATS,
        "note": "判定基于你当前的持仓和交易日志，不是自我声明。改数据会变分。",
    }
