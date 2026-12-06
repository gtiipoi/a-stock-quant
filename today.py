# -*- coding: utf-8 -*-
"""
today.py —— 今日必读
================================================================
打开工具第一眼：今天有什么事要处理。

聚合：
    到价提醒   跌破止损 / 接近止损 / 到减仓 / 突破压力
    持仓公告   最近 7 天的利好利空
    解禁       未来 30 天
    财报       未来 30 天
    仓位问题   满仓 / 单票超配
    纪律分
    大盘
"""

import time

_CACHE = {"ts": 0, "data": None}


def build(force: bool = False) -> dict:
    """聚合今日必读（缓存 5 分钟）"""
    if not force and _CACHE["data"] and time.time() - _CACHE["ts"] < 300:
        d = dict(_CACHE["data"])
        d["cached"] = True
        return d

    import positions as P
    from concurrent.futures import ThreadPoolExecutor

    items = P.load_items()
    acc = P.get_account() or {}
    codes = [it.get("code") for it in items if it.get("code")]

    # ── 并行预拉：公告 / 回购 / 财报 / 纪律 / 大盘 ──
    pre = {}

    def _fetch_notice():
        try:
            import notice as NT
            import datetime as dt
            cutoff = (dt.date.today() - dt.timedelta(days=7)).isoformat()
            out = []
            for c in codes[:5]:
                try:
                    nr = NT.fetch(c, limit=30)
                    for x in (nr.get("items") or []):
                        if x["date"] >= cutoff and x["sentiment"] != "neutral":
                            out.append({
                                "code": c, "date": x["date"], "title": x["title"],
                                "label": x["label"], "color": x["color"],
                                "reason": x.get("reason"), "url": x.get("url"),
                            })
                except Exception:
                    pass
            out.sort(key=lambda x: x["date"], reverse=True)
            return out[:5]
        except Exception:
            return []

    def _fetch_repurchase():
        try:
            import notice as NT
            for c in codes[:3]:
                rp = NT.repurchase(c)
                if rp.get("has"):
                    return {"code": c, "main": rp["main"]}
        except Exception:
            pass
        return None

    def _fetch_earnings():
        try:
            import calendar_fin as CF
            return CF.for_stocks(codes)
        except Exception:
            return None

    def _fetch_discipline():
        try:
            import discipline as D
            return D.check()
        except Exception:
            return None

    def _fetch_market():
        try:
            import market
            return market.market_snapshot()
        except Exception:
            return None

    def _fetch_unlock():
        try:
            import corporate as CO
            return CO.unlock_calendar(days=30)
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {
            "notice": ex.submit(_fetch_notice),
            "repurchase": ex.submit(_fetch_repurchase),
            "earnings": ex.submit(_fetch_earnings),
            "discipline": ex.submit(_fetch_discipline),
            "market": ex.submit(_fetch_market),
            "unlock": ex.submit(_fetch_unlock),
        }
        for k, f in futs.items():
            try:
                pre[k] = f.result(timeout=240)
            except Exception:
                pre[k] = None

    must_do = []    # 🔴 必须处理
    watch = []      # 🟡 要留意
    status = {}     # 状态

    # ══════════ ① 到价提醒 ══════════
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

        ar = AL.check_all(prov)
        for x in (ar.get("items") or []):
            if not x.get("ok"):
                continue
            lv = x.get("level")
            if lv in ("critical", "danger"):
                must_do.append({
                    "kind": "alert",
                    "icon": x.get("icon") or "🔴",
                    "title": f"{x.get('name') or x.get('code')} {x.get('title')}",
                    "text": x.get("text"),
                    "action": x.get("action"),
                    "code": x.get("code"),
                })
            elif lv == "warning":
                watch.append({
                    "kind": "alert",
                    "icon": "🟡",
                    "title": f"{x.get('name') or x.get('code')} {x.get('title')}",
                    "text": x.get("text"),
                    "action": x.get("action"),
                    "code": x.get("code"),
                })
        status["pnl"] = {
            "count": ar.get("count"),
            "counts": ar.get("counts"),
        }
    except Exception as e:
        status["alerts_error"] = str(e)[:80]

    # ══════════ ② 仓位问题 ══════════
    try:
        import quant as Q
        prices = {}
        for it in items:
            try:
                df = Q.load_data(it["code"])
                if df is not None and len(df):
                    prices[it["code"]] = float(df.iloc[-1]["close"])
            except Exception:
                pass

        total_value = sum(
            prices.get(it["code"], float(it.get("cost") or 0)) * int(it.get("shares") or 0)
            for it in items
        )
        cash = float(acc.get("cash") or 0)
        total_asset = total_value + cash if total_value + cash > 0 else 1

        if items:
            biggest = max(items, key=lambda x: prices.get(x["code"], 0) * int(x.get("shares") or 0))
            bval = prices.get(biggest["code"], 0) * int(biggest.get("shares") or 0)
            bpct = bval / total_asset * 100
            if bpct > 50:
                must_do.append({
                    "kind": "position",
                    "icon": "🎯",
                    "title": f"{biggest.get('name') or biggest['code']} 占 {bpct:.0f}%（纪律上限 30%）",
                    "text": f"单票超过一半仓位，一只票暴雷就没了",
                    "action": f"减到 {int(total_asset * 0.30 / prices.get(biggest['code'], 1))} 股以内",
                    "code": biggest["code"],
                })

        cash_pct = cash / total_asset * 100
        if cash_pct < 20 and items:
            watch.append({
                "kind": "position",
                "icon": "💰",
                "title": f"现金只剩 {cash:.0f} 元（{cash_pct:.1f}%）",
                "text": "跌了没有子弹补仓，机会来了也抓不住",
                "action": f"留 {total_asset * 0.2:.0f} 元现金",
            })

        status["asset"] = {
            "total_value": round(total_value, 0),
            "cash": round(cash, 0),
            "total_asset": round(total_asset, 0),
            "cash_pct": round(cash_pct, 1),
        }
    except Exception as e:
        status["position_error"] = str(e)[:80]

    # ══════════ ③ 持仓公告（用并行结果）══════════
    status["notices"] = pre.get("notice") or []
    rp = pre.get("repurchase")
    if rp:
        m = rp["main"]
        gap = ((m["price_high"] / m["price_now"] - 1) * 100
               if m.get("price_now") else None)
        watch.append({
            "kind": "repurchase",
            "icon": "🟢",
            "title": f"公司在回购（上限 {m['price_high']} 元，现价 {m['price_now']}）",
            "text": f"计划 {m['amt_low']/1e8:.1f}~{m['amt_high']/1e8:.1f} 亿，"
                    f"公司自己认为值 {m['price_high']} 块",
            "action": "打开公司资料看详情" if gap and gap > 15 else "",
            "code": rp["code"],
        })

    # ══════════ ④ 解禁（30天）══════════
    try:
        cal = pre.get("unlock")
        hits = []
        if cal and cal.get("items"):
            cs = set(codes)
            for u in cal["items"]:
                if u.get("code") in cs:
                    hits.append(u)
        for h in hits[:3]:
            watch.append({
                "kind": "unlock",
                "icon": "🔓",
                "title": f"{h.get('name')} {h.get('date')} 解禁 {h.get('ratio')}%",
                "text": "解禁 = 一批股票可以卖了，抛压可能很大",
                "action": "提前想好怎么应对",
                "code": h.get("code"),
            })
        status["unlock"] = len(hits)
    except Exception:
        pass

    # ══════════ ⑤ 财报（30天）══════════
    try:
        fin = pre.get("earnings")
        soon = [x for x in ((fin or {}).get("items") or []) if x.get("level") in ("soon", "late")]
        for x in soon[:3]:
            must_do.append({
                "kind": "earnings",
                "icon": "📊",
                "title": f"{x.get('name')} {x.get('status')}",
                "text": "财报公布前后波动通常很大",
                "action": "财报前想好是拿还是减",
                "code": x.get("code"),
            })
        status["earnings"] = len(soon)
    except Exception:
        pass

    # ══════════ ⑥ 纪律分 ══════════
    try:
        dr = pre.get("discipline")
        if not dr:
            raise RuntimeError("no discipline")
        status["discipline"] = {
            "score": dr.get("score"),
            "grade": dr.get("grade"),
            "color": dr.get("color"),
            "violated": dr.get("violated_count"),
            "total": dr.get("total_rules"),
            "verdict": dr.get("verdict"),
        }
        if dr.get("score", 100) < 60:
            watch.append({
                "kind": "discipline",
                "icon": "⚖️",
                "title": f"纪律分只有 {dr.get('score')}（{dr.get('grade')} 级）",
                "text": dr.get("verdict"),
                "action": "去纪律页看怎么改",
            })
    except Exception:
        pass

    # ══════════ ⑦ 大盘 ══════════
    try:
        snap = pre.get("market")
        if isinstance(snap, dict):
            status["market"] = snap
    except Exception:
        pass

    # ══════════ ⑧ 每日一句 ══════════
    try:
        import knowledge as KB
        status["quote"] = KB.daily_quote().get("quote")
    except Exception:
        pass

    # ══════════ 汇总 ══════════
    out = {
        "ok": True,
        "date": time.strftime("%Y-%m-%d"),
        "weekday": "周" + "日一二三四五六"[int(time.strftime("%w"))],
        "position_count": len(items),
        "must_do": must_do,
        "watch": watch,
        "status": status,
        "summary": _summary(len(must_do), len(watch), len(items)),
        "cached": False,
    }

    _CACHE["ts"] = time.time()
    _CACHE["data"] = out
    return out


def _summary(must, watch, pos):
    if not pos:
        return "还没有持仓。先加一只票，然后这里会告诉你每天该注意什么。"
    if must == 0 and watch == 0:
        return "今天没什么要处理的。持仓都在正常区间。"
    if must == 0:
        return f"{watch} 件要留意，但没有必须处理的。"
    return f"{must} 件必须处理，{watch} 件要留意。"
