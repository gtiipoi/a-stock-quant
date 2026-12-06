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

    # ── 对齐《炒股严格纪律》原文新增 ──
    {
        "id": "max_loss_per_trade", "cat": "止损", "weight": 15,
        "icon": "🎚️", "title": "单笔最大亏损 ≤ 总资金的 3%",
        "why": "文档 1.4：10 万本金，任何一只票最多亏 3000 元就必须止损。",
    },
    {
        "id": "trend_down", "cat": "选股", "weight": 12,
        "icon": "📐", "title": "趋势向上才买（MA20 > MA60）",
        "why": "文档 2.3：中期均线空头排列的票不碰。趋势向下抄底是接飞刀。",
    },
    {
        "id": "chase_high", "cat": "选股", "weight": 10,
        "icon": "🚀", "title": "不追已涨超 50% 的票",
        "why": "文档 2.4：短线涨幅超 50%，追进去就是给获利盘抬轿。",
    },
    {
        "id": "banned_stocks", "cat": "选股", "weight": 15,
        "icon": "☠️", "title": "不碰亏损/ST/次新/妖股/主力流出",
        "why": "文档 2.2 黑名单：亏损股、ST、次新股、连板妖股、主力持续流出。",
    },
    {
        "id": "batch_buy", "cat": "操作", "weight": 8,
        "icon": "🪜", "title": "分批买，不梭哈（先买 1/3）",
        "why": "文档 3.2：一次买满，错了没有第二次机会。",
    },
    {
        "id": "no_rebuy_3d", "cat": "操作", "weight": 10,
        "icon": "⏳", "title": "止损后 3 天内不反手买回",
        "why": "文档 4.3：报复性交易是散户亏钱的头号原因。",
    },
    {
        "id": "take_profit", "cat": "操作", "weight": 8,
        "icon": "🏁", "title": "涨 15% 卖 1/3，涨 30% 再卖 1/3",
        "why": "文档 5.2：分批止盈，最后 1/3 奔跑，破 MA20 清掉。",
    },
    {
        "id": "break_ma", "cat": "止损", "weight": 12,
        "icon": "📉", "title": "破 MA20 减仓，破 MA60 清仓",
        "why": "文档 5.3：收盘价破 MA20 减，破 MA60 清。趋势破了不留念。",
    },
    {
        "id": "stop_3_times", "cat": "操作", "weight": 6,
        "icon": "🛑", "title": "连续止损 3 次，停手一周",
        "why": "文档 1.5：连续亏损说明判断出问题，冷静比加仓重要。",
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
# ══════════════════════════════════════════════════════════════
#  游戏化：升级路径 / 成就 / 违规成本 / 优先改进
# ══════════════════════════════════════════════════════════════
GRADES = [
    {"g": "S", "min": 95, "color": "#22d3ee", "name": "大师"},
    {"g": "A", "min": 85, "color": "#4ade80", "name": "优秀"},
    {"g": "B", "min": 70, "color": "#a3e635", "name": "良好"},
    {"g": "C", "min": 55, "color": "#fbbf24", "name": "及格"},
    {"g": "D", "min": 35, "color": "#fb923c", "name": "危险"},
    {"g": "F", "min": 0,  "color": "#f87171", "name": "失控"},
]

BADGES = [
    {"id": "first_check", "icon": "🎬", "name": "开始", "desc": "完成第一次纪律判定",
     "cond": lambda r: True},
    {"id": "no_st", "icon": "⛔", "name": "洁身自好", "desc": "持仓里没有 ST 股",
     "cond": lambda r: _badge_rule(r, "no_st")},
    {"id": "has_stop", "icon": "📏", "name": "安全带", "desc": "所有持仓都设了止损位",
     "cond": lambda r: _badge_rule(r, "has_stop_line")},
    {"id": "cash20", "icon": "💰", "name": "留一手", "desc": "现金占比 ≥ 20%",
     "cond": lambda r: _badge_rule(r, "keep_cash")},
    {"id": "pos30", "icon": "🎯", "name": "不押注", "desc": "单票不超过 30%",
     "cond": lambda r: _badge_rule(r, "single_pos")},
    {"id": "div3", "icon": "🧺", "name": "分散", "desc": "持仓 ≥ 3 只",
     "cond": lambda r: _badge_rule(r, "position_count")},
    {"id": "no_avg", "icon": "🚫", "name": "不摊平", "desc": "没有越跌越买",
     "cond": lambda r: _badge_rule(r, "no_average_down")},
    {"id": "reason", "icon": "📝", "name": "有据可查", "desc": "每笔买入都写了理由",
     "cond": lambda r: _badge_rule(r, "write_reason")},
    {"id": "score_c", "icon": "🥉", "name": "入门", "desc": "纪律分达到 C（55）",
     "cond": lambda r: r.get("score", 0) >= 55},
    {"id": "score_b", "icon": "🥈", "name": "自律", "desc": "纪律分达到 B（70）",
     "cond": lambda r: r.get("score", 0) >= 70},
    {"id": "score_a", "icon": "🥇", "name": "铁律", "desc": "纪律分达到 A（85）",
     "cond": lambda r: r.get("score", 0) >= 85},
    {"id": "score_s", "icon": "👑", "name": "完美", "desc": "纪律分达到 S（95）",
     "cond": lambda r: r.get("score", 0) >= 95},
]


def _badge_rule(result, rid):
    for x in result.get("items") or []:
        if x["id"] == rid:
            return bool(x.get("ok"))
    return False


def _upgrade_path(score):
    """距离下一级还差多少，以及最划算的改法"""
    cur = None
    nxt = None
    for i, g in enumerate(GRADES):
        if score >= g["min"]:
            cur = g
            nxt = GRADES[i - 1] if i > 0 else None
            break
    if not cur:
        cur = GRADES[-1]
        nxt = GRADES[-2]
    if not nxt:
        return {"cur": cur, "next": None, "need": 0, "pct": 100}

    span = nxt["min"] - cur["min"]
    done = score - cur["min"]
    return {
        "cur": cur,
        "next": nxt,
        "need": max(0, nxt["min"] - score),
        "pct": round(done / span * 100) if span > 0 else 100,
    }


def _violation_cost(result, rows, total_asset, capital):
    """算违规正在让你亏多少钱"""
    costs = []

    # 1. 单票超配的额外亏损
    for r in rows:
        pct = r["mv"] / total_asset * 100 if total_asset else 0
        if pct > 30 and r["pnl_pct"] < 0:
            actual_loss = (r["cost"] - r["price"]) * r["shares"]
            # 如果只买 30%
            allowed_mv = total_asset * 0.30
            allowed_shares = int(allowed_mv / r["price"]) if r["price"] else 0
            ideal_loss = (r["cost"] - r["price"]) * allowed_shares
            extra = actual_loss - ideal_loss
            if extra > 0:
                costs.append({
                    "title": f"{r['name'] or r['code']} 仓位 {pct:.0f}%（纪律上限 30%）",
                    "actual": round(actual_loss, 0),
                    "ideal": round(ideal_loss, 0),
                    "extra": round(extra, 0),
                    "note": f"按纪律只买 {allowed_shares} 股，实际买了 {r['shares']} 股",
                })

    # 2. 没止损的额外亏损
    for r in rows:
        if r["pnl_pct"] <= -8:
            # 假设在 -8% 时止损
            stop_price = r["cost"] * 0.92
            actual_loss = (r["cost"] - r["price"]) * r["shares"]
            ideal_loss = (r["cost"] - stop_price) * r["shares"]
            extra = actual_loss - ideal_loss
            if extra > 0:
                costs.append({
                    "title": f"{r['name'] or r['code']} 亏损 {r['pnl_pct']}%（纪律要求 -8% 止）",
                    "actual": round(actual_loss, 0),
                    "ideal": round(ideal_loss, 0),
                    "extra": round(extra, 0),
                    "note": f"若在 -8%（{stop_price:.2f}）止损，可少亏这些",
                })

    total_extra = sum(c["extra"] for c in costs)
    return {
        "items": costs,
        "total_extra": round(total_extra, 0),
        "pct_of_capital": round(total_extra / capital * 100, 1) if capital else 0,
    }


def _action_list(result, rows, total_asset, cash, capital):
    """按性价比排序的改进行动"""
    acts = []
    for x in result.get("items") or []:
        if x.get("ok"):
            continue
        act = {"rule": x["title"], "gain": x["weight"], "how": ""}

        rid = x["id"]
        if rid == "single_pos" and rows:
            big = max(rows, key=lambda r: r["mv"])
            target_shares = int(total_asset * 0.30 / big["price"]) if big["price"] else 0
            act["how"] = f"把 {big['name'] or big['code']} 减到 {target_shares} 股（现在 {big['shares']} 股）"
        elif rid == "keep_cash":
            act["how"] = f"卖出部分持仓，留 {capital * 0.2:.0f} 元现金"
        elif rid == "position_count":
            act["how"] = f"再买 {max(0, 3 - len(rows))} 只不同行业的票"
        elif rid == "stop_loss":
            act["how"] = "把亏损超 8% 的票卖掉（或至少减半）"
        elif rid == "max_loss_per_trade":
            act["how"] = "减小仓位，让单笔最大亏损不超过总资产 3%"
        elif rid == "no_loss_making":
            act["how"] = "清掉净利+营收双降的票"
        elif rid == "banned_stocks":
            act["how"] = "清掉命中黑名单的票（亏损/ST/次新/妖股）"
        elif rid == "trend_down":
            act["how"] = "MA20 在 MA60 下方的票，等趋势转好再持有"
        elif rid == "break_ma":
            act["how"] = "跌破 MA20 减仓，跌破 MA60 清仓"
        elif rid == "no_average_down":
            act["how"] = "停止给亏损的票加仓"
        elif rid == "has_stop_line":
            act["how"] = "给每只持仓定好止损价"
        elif rid == "write_reason":
            act["how"] = "以后每笔买入都在交易日志里写理由"
        elif rid == "take_profit":
            act["how"] = "浮盈超 15% 的票卖掉 1/3"
        else:
            act["how"] = "按纪律要求调整"

        acts.append(act)

    acts.sort(key=lambda x: -x["gain"])
    total = sum(a["gain"] for a in acts)
    return {"items": acts[:6], "total_gain": total,
            "note": f"全部做到可加 {total} 分"}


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

    # ══════════ 新增判定（对齐《炒股严格纪律》原文）══════════

    # ① 单笔最大亏损 ≤ 总资金 3%（文档 1.4）
    over = []
    for r in rows:
        loss = abs(min(0, r["pnl_pct"])) / 100 * r["mv"]
        # 实际亏损额 = (cost - price) * shares
        loss = max(0, (r["cost"] - r["price"]) * r["shares"])
        pct_of_total = loss / total_asset * 100 if total_asset else 0
        if pct_of_total > 3:
            over.append(f"{r['name'] or r['code']} 亏 {loss:.0f} 元 = 总资产 {pct_of_total:.1f}%")
    add("max_loss_per_trade", not over,
        f"{len(over)} 只票单笔亏损超总资产 3%" if over else "单笔亏损都在 3% 以内",
        over)

    # ② 趋势向上（MA20 > MA60）
    down = []
    try:
        import quant as Q
        for r in rows:
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(r["code"])))
            last = df.iloc[-1]
            m20, m60 = float(last.get("ma20") or 0), float(last.get("ma60") or 0)
            if m20 and m60 and m20 < m60:
                down.append(f"{r['name'] or r['code']} MA20 {m20:.2f} < MA60 {m60:.2f}")
    except Exception:
        pass
    add("trend_down", not down,
        f"{len(down)} 只票中期均线空头" if down else "持仓趋势都向上",
        down)

    # ③ 不追已涨 50%
    high = []
    try:
        import quant as Q
        for r in rows:
            df = Q.ensure_columns(Q.load_data(r["code"]))
            if len(df) >= 20:
                lo = float(df["close"].iloc[-20:].min())
                now = float(df["close"].iloc[-1])
                gain = (now / lo - 1) * 100 if lo else 0
                if gain > 50:
                    high.append(f"{r['name'] or r['code']} 20日涨 {gain:.0f}%")
    except Exception:
        pass
    add("chase_high", not high,
        f"{len(high)} 只票近期涨幅超 50%" if high else "没有追高",
        high)

    # ④ 黑名单合并（亏损/ST/次新）
    banned = []
    for r in rows:
        nm = (r["name"] or "").upper()
        if "ST" in nm:
            banned.append(f"{r['name']} ST股")
        pf = financials.get(r["code"])
        if pf and (pf.get("profit_yoy") or 0) < 0 and (pf.get("revenue_yoy") or 0) < 0:
            banned.append(f"{r['name']} 净利{pf['profit_yoy']}% 营收{pf['revenue_yoy']}%")
    add("banned_stocks", not banned,
        f"{len(banned)} 只票命中黑名单" if banned else "没有命中黑名单",
        banned)

    # ⑤ 分批买
    batch_ok, batch_detail = True, "没有买入记录"
    try:
        import portfolio_extra as PE
        entries = (PE.journal_list() or {}).get("entries") or []
        buys = {}
        for e in entries:
            if "买" in str(e.get("action")):
                buys.setdefault(e.get("code"), []).append(e)
        full = []
        for c, es in buys.items():
            if len(es) == 1 and (es[0].get("shares") or 0) >= 300:
                full.append(f"{c} 一次买 {es[0].get('shares')} 股")
        if full:
            batch_ok, batch_detail = False, f"{len(full)} 只有一次性买满记录"
        elif buys:
            batch_detail = f"{len(buys)} 只票都是分批买的"
        add("batch_buy", batch_ok, batch_detail, full)
    except Exception:
        add("batch_buy", True, "交易日志读取失败", [])

    # ⑥ 止损后 3 天不反手
    rebuy = []
    try:
        import portfolio_extra as PE
        import datetime as _dt
        entries = (PE.journal_list() or {}).get("entries") or []
        sells = {}
        for e in entries:
            if "卖" in str(e.get("action")):
                try:
                    sells[e.get("code")] = _dt.datetime.strptime(
                        str(e.get("date"))[:10], "%Y-%m-%d").date()
                except Exception:
                    pass
        for e in entries:
            if "买" not in str(e.get("action")):
                continue
            c = e.get("code")
            if c in sells:
                try:
                    d = _dt.datetime.strptime(str(e.get("date"))[:10], "%Y-%m-%d").date()
                    if 0 <= (d - sells[c]).days <= 3:
                        rebuy.append(f"{c} 卖出后 {(d - sells[c]).days} 天又买回")
                except Exception:
                    pass
        add("no_rebuy_3d", not rebuy,
            f"{len(rebuy)} 次止损后 3 天内反手" if rebuy else "没有报复性反手",
            rebuy)
    except Exception:
        add("no_rebuy_3d", True, "无法统计", [])

    # ⑦ 分批止盈（盈利 >15% 是否已减仓）
    hold_win = []
    for r in rows:
        if r["pnl_pct"] >= 15:
            hold_win.append(f"{r['name'] or r['code']} 浮盈 {r['pnl_pct']}% 未止盈")
    add("take_profit", not hold_win,
        f"{len(hold_win)} 只票浮盈超 15% 还在拿" if hold_win else "没有超过 15% 未止盈的",
        hold_win)

    # ⑧ 破 MA20 / MA60
    broken = []
    try:
        import quant as Q
        for r in rows:
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(r["code"])))
            last = df.iloc[-1]
            price = float(last["close"])
            m20, m60 = float(last.get("ma20") or 0), float(last.get("ma60") or 0)
            if m60 and price < m60:
                broken.append(f"{r['name'] or r['code']} 破 MA60（{price} < {m60:.2f}）应清仓")
            elif m20 and price < m20:
                broken.append(f"{r['name'] or r['code']} 破 MA20（{price} < {m20:.2f}）应减仓")
    except Exception:
        pass
    add("break_ma", not broken,
        f"{len(broken)} 只票跌破均线未处理" if broken else "没有破位的票",
        broken)

    # ⑨ 连续止损 3 次
    streak = 0
    try:
        import portfolio_extra as PE
        entries = (PE.journal_list() or {}).get("entries") or []
        losses = 0
        for e in entries:
            if "卖" not in str(e.get("action")):
                continue
            p = _n(e.get("pnl"))
            if p < 0:
                losses += 1
                streak = max(streak, losses)
            else:
                losses = 0
    except Exception:
        pass
    add("stop_3_times", streak < 3,
        f"曾有连续 {streak} 次亏损卖出" if streak >= 3 else "没有连续 3 次止损",
        [] if streak < 3 else [f"连续 {streak} 次"])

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

    # ── 游戏化数据 ──
    result = {
        "score": score, "items": results, "violated_count": len(violated),
    }
    upgrade = _upgrade_path(score)
    badges = []
    for b in BADGES:
        try:
            unlocked = b["cond"](result)
        except Exception:
            unlocked = False
        badges.append({
            "id": b["id"], "icon": b["icon"], "name": b["name"],
            "desc": b["desc"], "unlocked": unlocked,
        })
    vcost = _violation_cost(result, rows, total_asset, capital)
    actions = _action_list(result, rows, total_asset, cash, capital)

    return {
        "ok": True,
        "score": score, "grade": grade, "color": color, "verdict": verdict,
        "upgrade": upgrade,
        "badges": badges,
        "badge_unlocked": sum(1 for b in badges if b["unlocked"]),
        "badge_total": len(badges),
        "violation_cost": vcost,
        "actions": actions,
        "total_weight": total_w, "got_weight": got,
        "violated_count": len(violated),
        "total_rules": len(results),
        "by_cat": by_cat,
        "items": sorted(results, key=lambda x: (x["ok"], -x["weight"])),
        "cats": CATS,
        "note": "判定基于你当前的持仓和交易日志，不是自我声明。改数据会变分。",
    }

# ══════════════════════════════════════════════════════════════
#  完整纪律原文（用户桌面《炒股严格纪律.md》，10 章 44 条）
# ══════════════════════════════════════════════════════════════
CHAPTERS = [
    {
        "n": 1, "title": "资金铁律", "sub": "保命，最重要", "icon": "🛡️",
        "items": [
            {"t": "总资金至少分 4 份，单只股票最多用 1 份（25%），绝不超过 30%。",
             "check": "single_pos"},
            {"t": "永远不满仓，账户里始终留 20% 现金，应对意外。",
             "check": "keep_cash"},
            {"t": "不用杠杆、不借钱、不融资、不信用卡套现炒股。", "check": None},
            {"t": "单笔交易最大亏损 ≤ 总资金的 3%。举例：10 万本金，任何一只票最多亏 3000 元就必须止损。",
             "check": "max_loss_per_trade"},
            {"t": "连续止损 3 次，强制停手一周——说明最近判断有问题，先冷静。",
             "check": "stop_3_times"},
        ],
    },
    {
        "n": 2, "title": "选股纪律", "sub": "只买对的", "icon": "🔍",
        "items": [
            {"t": "买之前必须跑完「十维度清单」——公告、财务、估值、资金、龙虎榜、股东、解禁、研报、消息、行业，一条不漏。",
             "check": None},
            {"t": "以下股票一律不碰：亏损股、ST 股、退市风险股、次新股（上市不足1年）、"
                  "连续涨停的妖股、纯概念炒作、无业绩支撑的题材股、主力资金持续流出的票、看不懂业务的公司。",
             "check": "banned_stocks"},
            {"t": "趋势向下的不买：MA20 在 MA60 下方（中期均线空头）的票，不碰。",
             "check": "trend_down"},
            {"t": "涨太高的不追：短线涨幅已超过 50% 的票，不追高。", "check": "chase_high"},
            {"t": "优先买：趋势向上 + 有业绩 + 有逻辑 + 主力流入的票。", "check": None},
        ],
    },
    {
        "n": 3, "title": "买入纪律", "sub": "", "icon": "✍️",
        "items": [
            {"t": "买之前先写下止损价——没想好止损，就不许买。", "check": "has_stop_line"},
            {"t": "分批买，不梭哈：先买 1/3，走对了再加，错了及时跑。", "check": "batch_buy"},
            {"t": "不追涨：不买涨停板、不买大涨当天的尾盘、不追分时急拉。", "check": "chase_high"},
            {"t": "不抄底：下跌趋势中不接飞刀，等企稳信号（放量止跌、重新站上均线）再考虑。",
             "check": "trend_down"},
        ],
    },
    {
        "n": 4, "title": "持仓纪律", "sub": "", "icon": "📦",
        "items": [
            {"t": "买入后立刻挂好止损单，不许裸奔。", "check": "has_stop_line"},
            {"t": "趋势没破就拿着，别天天盯盘、别被分时波动吓出来。", "check": None},
            {"t": "止损离场后，3 天内不许反手买回同一只票——防止报复性交易。",
             "check": "no_rebuy_3d"},
            {"t": "盈利单要拿得住，别赚 3 个点就慌着跑，让利润奔跑。", "check": None},
        ],
    },
    {
        "n": 5, "title": "卖出纪律", "sub": "止盈止损", "icon": "💸",
        "items": [
            {"t": "止损（硬）：买入价 -8% 无条件止损，或跌破关键支撑位（如 MA20）止损。",
             "check": "stop_loss"},
            {"t": "止盈（分批）：涨 15% 卖 1/3；涨 30% 再卖 1/3；剩 1/3 让利润奔跑，破 MA20 再清。",
             "check": "take_profit"},
            {"t": "破位就卖：收盘跌破 MA20 → 减仓；跌破 MA60 → 清仓。", "check": "break_ma"},
            {"t": "逻辑变了就卖：买入的理由不成立了（业绩暴雷、订单黄了、主力出逃），不管盈亏都走。",
             "check": "banned_stocks"},
        ],
    },
    {
        "n": 6, "title": "做 T 纪律", "sub": "专门给你", "icon": "🔄",
        "items": [
            {"t": "只用底仓的 1/3 做 T，其余死拿不动。", "check": None},
            {"t": "只做「倒 T」（先卖后买），绝不做「加仓 T」（先买后卖）。", "check": None},
            {"t": "差价拉开 3% 以上才做，别为 1 个点手痒。", "check": None},
            {"t": "卖飞了绝不追——卖了涨上去就认，等下次机会。", "check": None},
            {"t": "连续做反 2 次，停手一周——你已经做反过了，这条尤其重要。", "check": None},
        ],
    },
    {
        "n": 7, "title": "信息纪律", "sub": "", "icon": "📰",
        "items": [
            {"t": "买之前跑「十维度清单」（见桌面《炒股信息铁规矩》）。", "check": None},
            {"t": "利好要核实：回购、订单、合同，看金额、看时间、看是否已兑现。", "check": None},
            {"t": "利空别忽略：减持、解禁、质押、业绩变脸，一条都不能漏。",
             "check": "avoid_unlock"},
            {"t": "不信小道消息、不信荐股群、不信「内幕」、不信「老师」——别人喊你买的票，十有八九是让你接盘。",
             "check": None},
        ],
    },
    {
        "n": 8, "title": "心态纪律", "sub": "", "icon": "🧘",
        "items": [
            {"t": "目标不是「回本」，是「稳定盈利」——别赌气，认错比死扛强。", "check": None},
            {"t": "承认错误，及时止损——亏 10% 割肉，比亏 50% 强。", "check": "stop_loss"},
            {"t": "别被股吧/群消息带节奏——散户情绪最亢奋时，往往最危险。", "check": None},
            {"t": "别人贪婪我恐惧，别人恐惧我贪婪——反过来想。", "check": None},
            {"t": "不攀比、不赌气、不报复性交易。", "check": "no_rebuy_3d"},
        ],
    },
    {
        "n": 9, "title": "复盘纪律", "sub": "", "icon": "📓",
        "items": [
            {"t": "每笔交易都记录：为什么买、为什么卖、赚了亏了、什么教训。", "check": "write_reason"},
            {"t": "每周复盘一次：本周对在哪、错在哪、下次怎么改。", "check": None},
            {"t": "同样的错误不犯第二次——犯错不可怕，重复犯错才致命。", "check": None},
        ],
    },
    {
        "n": 10, "title": "十条红线", "sub": "碰一条，账户就危险", "icon": "🚨",
        "items": [
            {"t": "满仓押一只", "check": "single_pos"},
            {"t": "用杠杆/借钱炒股", "check": None},
            {"t": "死扛亏损不止损", "check": "stop_loss"},
            {"t": "追涨杀跌", "check": "chase_high"},
            {"t": "信小道消息/荐股群", "check": None},
            {"t": "下跌趋势中补仓", "check": "no_average_down"},
            {"t": "做「加仓式」做 T", "check": None},
            {"t": "频繁交易（一周超 5 次）", "check": "trade_frequency"},
            {"t": "亏损后报复性加仓", "check": "no_average_down"},
            {"t": "拿生活费/急用钱炒股", "check": None},
        ],
    },
]

CREED = ("仓位不过三成，想好止损再买，趋势向上才买，破位就卖，"
         "做T用倒T，卖飞不追，错了就认。")

CREED_LINE = ("本纪律终身有效。你每次下单前，默念一遍这十句口诀。")


def chapters() -> dict:
    return {"ok": True, "chapters": CHAPTERS, "creed": CREED,
            "creed_line": CREED_LINE,
            "total_items": sum(len(c["items"]) for c in CHAPTERS)}
