# -*- coding: utf-8 -*-
"""
compare.py —— 多股对比
================================================================
选 2~5 只票并排看：价格、估值、财务、技术、资金、筹码
"""

import time
from concurrent.futures import ThreadPoolExecutor

_CACHE = {}


def _one(code: str, fin_map: dict = None) -> dict:
    """拉一只票的全部对比数据

    fin_map: 预先拉好的财务数据（{code: performance}），避免每只票重复拉全市场
    """
    out = {"code": code, "ok": False, "errors": []}

    # 行情 + 技术
    try:
        import quant as Q
        df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else last
        price = float(last["close"])
        out["name"] = Q.stock_name(code)
        out["price"] = round(price, 2)
        out["change_pct"] = round((price / float(prev["close"]) - 1) * 100, 2) \
            if float(prev["close"]) else 0
        out["ma20"] = round(float(last["ma20"]), 2) if last.get("ma20") == last.get("ma20") else None
        out["ma60"] = round(float(last["ma60"]), 2) if last.get("ma60") == last.get("ma60") else None
        _s, rating, sigs = Q.gen_signal(df)
        out["rating"] = rating
        out["score"] = _s
        out["signals"] = sigs or []
        lv = Q.key_levels(df) or {}
        out["resistance"] = (lv.get("resistance") or [{}])[0].get("price")
        out["support"] = (lv.get("support") or [{}])[0].get("price")

        # 20 日涨幅
        if len(df) >= 20:
            lo = float(df["close"].iloc[-20:].min())
            out["chg20"] = round((price / lo - 1) * 100, 1) if lo else None

        # ATR（波动率）
        out["atr"] = round(float(lv.get("atr") or 0), 2)
        out["ok"] = True
    except Exception as e:
        out["errors"].append(f"行情: {type(e).__name__}")

    # 财务（用预拉好的数据）
    try:
        p = (fin_map or {}).get(code)
        if p:
            out["eps"] = p.get("eps")
            out["profit_yi"] = p.get("profit_yi")
            out["profit_yoy"] = p.get("profit_yoy")
            out["revenue_yi"] = p.get("revenue_yi")
            out["revenue_yoy"] = p.get("revenue_yoy")
            out["roe"] = p.get("roe")
    except Exception as e:
        out["errors"].append(f"财务: {type(e).__name__}")

    # 回购
    try:
        import notice as NT
        rp = NT.repurchase(code)
        if rp.get("has"):
            m = rp["main"]
            out["repurchase"] = {
                "price_high": m["price_high"],
                "amt": f"{m['amt_low']/1e8:.1f}~{m['amt_high']/1e8:.1f}亿",
            }
    except Exception:
        pass

    # 公告利好利空数
    try:
        import notice as NT
        nr = NT.fetch(code, limit=100)
        if nr.get("stat"):
            out["notice_stat"] = nr["stat"]
    except Exception:
        pass

    return out


def run(codes: list) -> dict:
    codes = [str(c).zfill(6) for c in codes if c][:5]
    if len(codes) < 2:
        return {"ok": False, "error": "至少选 2 只票"}

    key = ",".join(sorted(codes))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        d = dict(hit[1])
        d["cached"] = True
        return d

    # ── 预热全局数据（只拉一次，所有票共享）──
    fin_map = {}
    try:
        import calendar_fin as CF
        fin = CF.for_stocks(codes)          # 一次传全部 code
        for x in (fin.get("items") or []):
            if x.get("code") and x.get("performance"):
                fin_map[x["code"]] = x["performance"]
    except Exception:
        pass

    # 触发全市场回购表 + 第一只票的公告（建立缓存）
    try:
        import notice as NT
        NT.repurchase(codes[0])
    except Exception:
        pass

    with ThreadPoolExecutor(max_workers=min(len(codes), 8)) as ex:
        results = list(ex.map(lambda c: _one(c, fin_map), codes))

    # 打分排序（综合）
    def total_score(x):
        s = 0
        if (x.get("score") or 0) > 0:
            s += 2
        elif (x.get("score") or 0) < 0:
            s -= 2
        if (x.get("profit_yoy") or 0) > 0:
            s += 2
        elif (x.get("profit_yoy") or 0) < -50:
            s -= 2
        if (x.get("roe") or 0) > 15:
            s += 2
        elif (x.get("roe") or 0) < 0:
            s -= 2
        if x.get("repurchase"):
            s += 2
        if (x.get("revenue_yoy") or 0) < -20:
            s -= 2
        return s

    for x in results:
        x["rank_score"] = total_score(x)

    ranked = sorted(results, key=lambda x: -x["rank_score"])
    best = ranked[0] if ranked else None

    out = {
        "ok": True,
        "codes": codes,
        "items": results,
        "best": best["code"] if best else None,
        "best_name": best.get("name") if best else None,
        "verdict": _verdict(best, results),
        "cached": False,
    }
    _CACHE[key] = (time.time(), out)
    return out


def _verdict(best, items):
    if not best:
        return "没有可对比的数据"
    good = [x for x in items if x.get("rank_score", 0) > 0]
    bad = [x for x in items if x.get("rank_score", 0) < 0]
    parts = [f"{best.get('name') or best['code']} 综合最强（{best['rank_score']:+d} 分）"]
    if bad:
        parts.append(f"{'、'.join(x.get('name') or x['code'] for x in bad[:2])} 明显偏弱")
    if not good:
        parts.append("这几只都不太理想，建议再看看别的")
    return "；".join(parts)
