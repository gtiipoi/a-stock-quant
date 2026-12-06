# -*- coding: utf-8 -*-
"""
bottom.py —— 底部反转扫描
================================================================
只看 K 线，不看基本面。找「跌了很久、最近出现反转迹象」的票。

七个信号（各有权重）：
    ① 深跌      60 日最高到近期最低，跌幅 > 25%
    ② 缩量止跌  最近 5 日成交量比之前 25 日明显萎缩
    ③ 长下影    最近 5 日出现 ≥2 根长下影线（探底回升）
    ④ MACD 底背离  股价创新低，但 MACD 的 DIF 没有创新低
    ⑤ KDJ 超卖金叉  J 值从 20 以下回升，K 上穿 D
    ⑥ 均线收敛  MA5 上穿 MA10，或 MA5 拐头向上
    ⑦ 放量突破  最近 3 日放量且收阳

评分越高，反转概率越大。但**这只是概率，不是保证**。
"""

import time
from concurrent.futures import ThreadPoolExecutor

_CACHE = {"ts": 0, "data": None, "key": ""}


def _n(v, d=0.0):
    try:
        f = float(v)
        return f if f == f else d
    except Exception:
        return d


def scan_one(code: str) -> dict:
    """扫描一只票"""
    import quant as Q

    out = {
        "code": code, "name": "", "ok": False,
        "score": 0, "signals": [], "price": None,
        "drop": None, "rise_from_low": None,
    }

    try:
        df = Q.ensure_columns(Q.load_data(code, adjust="qfq"))
        if df is None or len(df) < 60:
            out["error"] = "数据不足 60 天"
            return out

        df = Q.compute_indicators(df)
        out["name"] = Q.stock_name(code)

        close = df["close"].values
        high = df["high"].values
        low = df["low"].values
        open_ = df["open"].values
        vol = df["volume"].values
        n = len(df)

        price = float(close[-1])
        out["price"] = round(price, 2)

        # ══════════ ① 深跌 ══════════
        win60 = min(60, n)
        h60 = float(max(high[-win60:]))
        l5 = float(min(low[-5:]))
        drop = (l5 / h60 - 1) * 100
        out["drop"] = round(drop, 1)

        if drop > -20:
            # 没跌够，直接排除
            out["error"] = f"跌幅不足（{drop:.1f}%）"
            return out

        s = 0
        if drop <= -40:
            s += 30
            out["signals"].append(f"深跌 {drop:.0f}%（从 {h60:.2f} 跌到 {l5:.2f}）")
        elif drop <= -30:
            s += 22
            out["signals"].append(f"跌幅 {drop:.0f}%")
        else:
            s += 15
            out["signals"].append(f"跌幅 {drop:.0f}%")

        # ══════════ ② 缩量止跌 ══════════
        v5 = float(vol[-5:].mean())
        v25 = float(vol[-30:-5].mean()) if n >= 30 else v5
        vr = v5 / v25 if v25 > 0 else 1
        if 0.5 < vr < 0.85:
            s += 12
            out["signals"].append(f"缩量止跌（近5日均量是之前的 {vr:.0%}）")
        elif vr <= 0.5:
            s += 8
            out["signals"].append(f"极度缩量（{vr:.0%}）")

        # ══════════ ③ 长下影线 ══════════
        shadows = 0
        for i in range(max(0, n - 5), n):
            body = abs(close[i] - open_[i])
            lower = min(open_[i], close[i]) - low[i]
            rng = high[i] - low[i]
            if rng > 0 and lower / rng > 0.5 and body / rng < 0.4:
                shadows += 1
        if shadows >= 2:
            s += 12
            out["signals"].append(f"最近5日 {shadows} 根长下影（探底回升）")
        elif shadows == 1:
            s += 6
            out["signals"].append("最近5日 1 根长下影")

        # ══════════ ④ MACD 底背离 ══════════
        try:
            dif = df["dif"].values
            # 找近 40 日内的两个低点
            seg = min(40, n)
            p1 = int(min(range(n - seg, n), key=lambda i: close[i]))       # 最低点
            p2 = int(min(range(n - seg, p1), key=lambda i: close[i])) if p1 > n - seg + 3 else None
            if p2 is not None and close[p1] < close[p2] and _n(dif[p1]) > _n(dif[p2]):
                s += 18
                out["signals"].append(
                    f"MACD 底背离（股价新低 {close[p1]:.2f} < {close[p2]:.2f}，"
                    f"DIF 抬升 {_n(dif[p1]):.3f} > {_n(dif[p2]):.3f}）")
        except Exception:
            pass

        # ══════════ ⑤ KDJ 超卖金叉 ══════════
        try:
            k_ = df["kdj_k"].values if "kdj_k" in df.columns else None
            d_ = df["kdj_d"].values if "kdj_d" in df.columns else None
            j_ = df["kdj_j"].values if "kdj_j" in df.columns else None
            if k_ is not None and d_ is not None:
                if k_[-1] > d_[-1] and k_[-2] <= d_[-2]:
                    s += 12
                    out["signals"].append(
                        f"KDJ 金叉（K {k_[-1]:.1f} 上穿 D {d_[-1]:.1f}）")
                if j_ is not None and j_[-3:].min() < 20:
                    s += 6
                    out["signals"].append(f"J 值曾低于 20（{j_[-3:].min():.1f}）")
        except Exception:
            pass

        # ══════════ ⑥ 均线收敛 ══════════
        try:
            ma5 = df["ma5"].values
            ma10 = df["ma10"].values if "ma10" in df.columns else None
            if ma10 is not None and len(ma10) > 3:
                if ma5[-1] > ma10[-1] and ma5[-2] <= ma10[-2]:
                    s += 14
                    out["signals"].append("MA5 上穿 MA10（短期转强）")
                elif ma5[-1] > ma5[-2] and ma5[-2] > ma5[-3]:
                    s += 8
                    out["signals"].append("MA5 连续 2 日拐头向上")
        except Exception:
            pass

        # ══════════ ⑦ 放量突破 ══════════
        try:
            last3 = list(zip(open_[-3:], close[-3:], vol[-3:]))
            v_avg = float(vol[-30:-3].mean()) if n >= 30 else float(vol.mean())
            up_vol = sum(1 for o, c, v in last3 if c > o and v > v_avg * 1.3)
            if up_vol >= 1:
                s += 12
                out["signals"].append(f"最近3日有 {up_vol} 天放量收阳")
        except Exception:
            pass

        # ══════════ 距离底部涨幅（太晚就不追）══════════
        rise = (price / l5 - 1) * 100
        out["rise_from_low"] = round(rise, 1)
        if rise > 25:
            s = int(s * 0.6)
            out["signals"].append(f"已从底部反弹 {rise:.0f}%（追高风险）")
        elif rise > 15:
            s = int(s * 0.8)
            out["signals"].append(f"已反弹 {rise:.0f}%")
        elif rise < 5:
            out["signals"].append("还在底部附近（未启动）")

        # 关键位
        try:
            lv = Q.key_levels(df) or {}
            out["support"] = (lv.get("support") or [{}])[0].get("price")
            out["resistance"] = (lv.get("resistance") or [{}])[0].get("price")
            out["ma20"] = round(float(df["ma20"].values[-1]), 2) if "ma20" in df.columns else None
            out["ma60"] = round(float(df["ma60"].values[-1]), 2) if "ma60" in df.columns else None
        except Exception:
            pass

        out["score"] = min(100, s)
        out["ok"] = True

    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:60]}"

    return out


def scan(codes: list, min_score: int = 40, workers: int = 12) -> dict:
    """批量扫描"""
    codes = [str(c).zfill(6) for c in codes if c]
    if not codes:
        return {"ok": False, "error": "没有股票可扫"}

    key = ",".join(sorted(codes)) + f"_{min_score}"
    if _CACHE["data"] and _CACHE["key"] == key and time.time() - _CACHE["ts"] < 600:
        d = dict(_CACHE["data"])
        d["cached"] = True
        return d

    results = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(scan_one, codes):
            results.append(r)

    hits = [x for x in results if x.get("ok") and x["score"] >= min_score]
    hits.sort(key=lambda x: -x["score"])

    out = {
        "ok": True,
        "scanned": len(codes),
        "hit": len(hits),
        "min_score": min_score,
        "items": hits,
        "excluded": len([x for x in results if not x.get("ok")]),
        "cached": False,
        "note": "纯 K 线信号，不含基本面。分数越高反转概率越大，但不是保证。",
    }
    _CACHE["ts"] = time.time()
    _CACHE["data"] = out
    _CACHE["key"] = key
    return out


def default_pool() -> list:
    """默认扫描池：持仓 + 自选 + 本地缓存"""
    codes = set()

    try:
        import positions as P
        for it in P.load_items():
            if it.get("code"):
                codes.add(str(it["code"]).zfill(6))
    except Exception:
        pass

    try:
        import os
        if os.path.isdir("cache"):
            for f in os.listdir("cache"):
                if f.endswith(".csv"):
                    c = f.replace(".csv", "").split("_")[0]
                    if c.isdigit() and len(c) == 6:
                        codes.add(c)
    except Exception:
        pass

    return sorted(codes)

def scan_market(top_n: int = 300, min_score: int = 40, workers: int = 12) -> dict:
    """全市场扫描：先用实时跌幅榜粗筛，再对候选做 K 线分析

    为什么这么筛：
    - 全市场 5200 只每只拉 120 天 K 线 = 1~4 小时，跑不完
    - 今日跌幅前 N 名是「还在跌/刚跌」的，这里面出底部反转的概率最大
    - 先粗筛再细看，300 只约 1~2 分钟
    """
    import market

    try:
        snap = market.market_snapshot()
        rows = snap[0] if isinstance(snap, tuple) else snap
    except Exception as e:
        return {"ok": False, "error": f"拿不到实时快照：{type(e).__name__}"}

    if not rows:
        return {"ok": False, "error": "实时快照为空"}

    # 只要今天在跌的（pct < 0），按跌幅从小到大（跌最多在前）
    cand = [x for x in rows if isinstance(x.get("pct"), (int, float)) and x["pct"] < 0]
    cand.sort(key=lambda x: x["pct"])
    picked = cand[:top_n]

    codes = []
    for x in picked:
        c = str(x.get("code") or "").zfill(6)
        if c.isdigit() and len(c) == 6:
            codes.append(c)
    codes = list(dict.fromkeys(codes))

    if not codes:
        return {"ok": False, "error": "跌幅榜里没有可用代码"}

    r = scan(codes, min_score=min_score, workers=workers)
    r["mode"] = "market"
    r["pool_size"] = len(cand)
    r["picked"] = len(codes)
    r["note"] = (f"从全市场 {len(rows)} 只里取今日跌幅前 {len(codes)} 名做 K 线分析。"
                 f"分数越高反转概率越大，但不是保证。")
    return r

def scan_local(min_score: int = 40, workers: int = 12) -> dict:
    """扫本地库里**所有**票（用于抓「缓慢阴跌型」）

    前提：已经跑过 prefetch 预取，本地有大量 K 线缓存。
    """
    import prefetch as PF

    codes = PF.local_codes()
    if not codes:
        return {"ok": False, "error": "本地库是空的，先在页面上跑一次「后台预取」"}

    r = scan(codes, min_score=min_score, workers=workers)
    cov = PF.coverage()
    r["mode"] = "local"
    r["pool_size"] = len(codes)
    r["picked"] = len(codes)
    r["coverage"] = cov
    r["note"] = (f"扫本地库全部 {len(codes)} 只（全市场 {cov['total']} 只，覆盖率 {cov['pct']}%）。"
                 f"这个模式能抓到「缓慢阴跌半年、最近悄悄止跌」的票。")
    return r
