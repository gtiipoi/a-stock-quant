# -*- coding: utf-8 -*-
"""
backtest.py —— 底部反转信号回测
================================================================
回答一个问题：这个信号到底准不准？

做法：
1. 拿一批票的历史日线
2. 从第 60 天开始，每个交易日都用「当天为止」的数据算一次反转分数
3. 分数 ≥ 阈值 → 记为一次「买入信号」
4. 统计信号之后 5 / 10 / 20 个交易日的涨跌
5. 输出：样本数、胜率、平均涨幅、最大回撤、盈亏比

注意：
- 只用当天及之前的数据算分数（不会偷看未来）
- 同一次「底部」如果连续几天都出信号，只算第一次（避免重复计数）
"""

import time
from concurrent.futures import ThreadPoolExecutor

_CACHE = {"ts": 0, "key": "", "data": None}


def _score_at(df, idx: int) -> int:
    """在第 idx 根 K 线上算反转分数（只用 0..idx 的数据）"""
    import quant as Q

    sub = df.iloc[:idx + 1]
    if len(sub) < 60:
        return 0

    close = sub["close"].values
    high = sub["high"].values
    low = sub["low"].values
    open_ = sub["open"].values
    vol = sub["volume"].values
    n = len(sub)

    price = float(close[-1])

    # ① 深跌
    win60 = min(60, n)
    h60 = float(max(high[-win60:]))
    l5 = float(min(low[-5:]))
    if h60 <= 0 or l5 <= 0 or price <= 0:
        return 0
    drop = (l5 / h60 - 1) * 100
    if drop > -20:
        return 0

    s = 0
    if drop <= -40:
        s += 30
    elif drop <= -30:
        s += 22
    else:
        s += 15

    # ② 缩量止跌
    v5 = float(vol[-5:].mean())
    v25 = float(vol[-30:-5].mean()) if n >= 30 else v5
    vr = v5 / v25 if v25 > 0 else 1
    if 0.5 < vr < 0.85:
        s += 12
    elif vr <= 0.5:
        s += 8

    # ③ 长下影
    shadows = 0
    for i in range(max(0, n - 5), n):
        body = abs(close[i] - open_[i])
        lower = min(open_[i], close[i]) - low[i]
        rng = high[i] - low[i]
        if rng > 0 and lower / rng > 0.5 and body / rng < 0.4:
            shadows += 1
    if shadows >= 2:
        s += 12
    elif shadows == 1:
        s += 6

    # ④ MACD 底背离
    try:
        if "dif" in sub.columns:
            dif = sub["dif"].values
            seg = min(40, n)
            p1 = int(min(range(n - seg, n), key=lambda i: close[i]))
            if p1 > n - seg + 3:
                p2 = int(min(range(n - seg, p1), key=lambda i: close[i]))
                if close[p1] < close[p2] and float(dif[p1]) > float(dif[p2]):
                    s += 18
    except Exception:
        pass

    # ⑤ KDJ
    try:
        if "kdj_k" in sub.columns and "kdj_d" in sub.columns:
            k_ = sub["kdj_k"].values
            d_ = sub["kdj_d"].values
            if k_[-1] > d_[-1] and k_[-2] <= d_[-2]:
                s += 12
            if "kdj_j" in sub.columns:
                j_ = sub["kdj_j"].values
                if j_[-3:].min() < 20:
                    s += 6
    except Exception:
        pass

    # ⑥ 均线收敛
    try:
        if "ma5" in sub.columns and "ma10" in sub.columns:
            ma5 = sub["ma5"].values
            ma10 = sub["ma10"].values
            if len(ma10) > 3:
                if ma5[-1] > ma10[-1] and ma5[-2] <= ma10[-2]:
                    s += 14
                elif ma5[-1] > ma5[-2] > ma5[-3]:
                    s += 8
    except Exception:
        pass

    # ⑦ 放量突破
    try:
        last3 = list(zip(open_[-3:], close[-3:], vol[-3:]))
        v_avg = float(vol[-30:-3].mean()) if n >= 30 else float(vol.mean())
        up_vol = sum(1 for o, c, v in last3 if c > o and v > v_avg * 1.3)
        if up_vol >= 1:
            s += 12
    except Exception:
        pass

    # 距底惩罚（l5 已经判过 >0）
    rise = (price / l5 - 1) * 100
    if rise > 25:
        s = int(s * 0.6)
    elif rise > 15:
        s = int(s * 0.8)

    return min(100, s)


def _one(code: str, threshold: int, hold_days: list, min_gap: int,
         start_date: str = "2020-01-01", max_ret: float = 50.0,
         bm=None) -> dict:
    """回测一只票（v2：限时间 + 剔异常值）"""
    import quant as Q

    try:
        df = Q.ensure_columns(Q.load_data(code, adjust="qfq"))
        if df is None or len(df) < 90:
            return {"code": code, "signals": [], "error": "数据不足"}
        df = Q.compute_indicators(df)
    except Exception as e:
        return {"code": code, "signals": [], "error": f"{type(e).__name__}"}

    # 限时间范围（但保留 start 之前的数据用来算指标）
    df["_d"] = df["date"].astype(str).str.slice(0, 10)
    valid_from = int(df[df["_d"] >= start_date].index.min() or 60)
    valid_from = max(60, valid_from)

    close = df["close"].values
    n = len(df)

    signals = []
    last_idx = -min_gap - 1

    for i in range(valid_from, n):
        if i - last_idx < min_gap:
            continue
        sc = _score_at(df, i)
        if sc < threshold:
            continue
        last_idx = i
        sig = {
            "date": str(df.iloc[i].get("date"))[:10],
            "score": sc,
            "buy": round(float(close[i]), 2),
        }
        # 后续涨跌
        bad = False
        for h in hold_days:
            j = i + h
            if j < n:
                ret = (float(close[j]) / close[i] - 1) * 100
                # 异常值剔除（停复牌/数据错误）
                if abs(ret) > max_ret:
                    bad = True
                    break
                sig[f"d{h}"] = round(ret, 2)
                seg_high = float(max(df["high"].values[i + 1:j + 1]))
                seg_low = float(min(df["low"].values[i + 1:j + 1]))
                mx = (seg_high / close[i] - 1) * 100
                mn = (seg_low / close[i] - 1) * 100
                if abs(mx) > max_ret * 3 or abs(mn) > max_ret * 3:
                    bad = True
                    break
                sig[f"d{h}_max"] = round(mx, 2)
                sig[f"d{h}_min"] = round(mn, 2)
        if not bad:
            # 同期大盘基准
            d0 = sig["date"]
            for h in hold_days:
                b = _bm_ret(bm, d0, h)
                if b is not None:
                    sig[f"bm{h}"] = b
            signals.append(sig)

    try:
        name = Q.stock_name(code)
    except Exception:
        name = code
    return {"code": code, "name": name, "signals": signals}


_BM = {"df": None, "ts": 0}


def _load_benchmark():
    """加载大盘日线（上证指数）"""
    import time as _t
    if _BM["df"] is not None and _t.time() - _BM["ts"] < 3600:
        return _BM["df"]
    try:
        import quant as Q
        for sym in ("sh000001", "000001", "sh000300"):
            try:
                df = Q.load_data(sym)
                if df is not None and len(df) > 100:
                    df = df.copy()
                    df["_d"] = df["date"].astype(str).str.slice(0, 10)
                    df = df.set_index("_d")
                    _BM["df"] = df
                    _BM["ts"] = _t.time()
                    return df
            except Exception:
                continue
    except Exception:
        pass
    return None


def _bm_ret(bm, date: str, days: int) -> float | None:
    """某个日期之后 days 天，大盘涨了多少"""
    if bm is None:
        return None
    try:
        # 找这个日期在指数里的位置（用 searchsorted 找最近）
        idx = bm.index.searchsorted(date)
        if idx >= len(bm) - days:
            return None
        start = float(bm["close"].iloc[idx])
        end = float(bm["close"].iloc[idx + days])
        if start <= 0:
            return None
        return round((end / start - 1) * 100, 2)
    except Exception:
        return None


def run(codes: list, threshold: int = 55, hold_days=None,
        min_gap: int = 10, workers: int = 6,
        start_date: str = "2020-01-01", max_ret: float = 50.0) -> dict:
    """跑回测

    threshold: 分数门槛
    hold_days: 持有天数（默认 5/10/20）
    min_gap:   两次信号最少间隔几天（避免同一次底部重复计数）
    """
    if hold_days is None:
        hold_days = [5, 10, 20]

    codes = [str(c).zfill(6) for c in codes if c][:600]
    if not codes:
        return {"ok": False, "error": "没有股票可回测"}

    key = f"{','.join(sorted(codes))}_{threshold}_{min_gap}_{hold_days}_{start_date}_{max_ret}"
    if _CACHE["data"] and _CACHE["key"] == key and time.time() - _CACHE["ts"] < 1800:
        d = dict(_CACHE["data"])
        d["cached"] = True
        return d

    t0 = time.time()
    bm = _load_benchmark()
    results = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(
                lambda c: _one(c, threshold, hold_days, min_gap, start_date, max_ret, bm),
                codes):
            results.append(r)

    # 汇总
    all_sig = []
    for r in results:
        for s in r.get("signals") or []:
            s["code"] = r["code"]
            s["name"] = r.get("name")
            all_sig.append(s)

    stat = {}
    for h in hold_days:
        vals = [s[f"d{h}"] for s in all_sig if f"d{h}" in s]
        if not vals:
            stat[f"d{h}"] = None
            continue
        wins = [v for v in vals if v > 0]
        stat[f"d{h}"] = {
            "count": len(vals),
            "win": len(wins),
            "win_rate": round(len(wins) / len(vals) * 100, 1),
            "avg": round(sum(vals) / len(vals), 2),
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(v for v in vals if v <= 0) / (len(vals) - len(wins)), 2)
            if len(wins) < len(vals) else None,
            "best": max(vals),
            "worst": min(vals),
            "median": round(sorted(vals)[len(vals) // 2], 2),
            # 超额收益（扣除同期大盘）
            "excess": round(
                sum(v for v in vals) / len(vals)
                - (sum(bvs) / len(bvs) if (bvs := [s[f"bm{h}"] for s in all_sig
                                                  if f"bm{h}" in s]) else 0), 2),
            "bm_avg": round(sum(bvs) / len(bvs), 2) if bvs else None,
        }

    # 按分数分档看
    bands = [(80, 100, "80+"), (75, 79, "75~79"), (70, 74, "70~74"),
             (65, 69, "65~69"), (60, 64, "60~64"), (55, 59, "55~59"),
             (50, 54, "50~54"), (45, 49, "45~49")]
    by_score = {}
    for lo, hi, label in bands:
        vs = [s["d10"] for s in all_sig
              if lo <= s["score"] <= hi and "d10" in s]
        if vs:
            bvs2 = [s["bm10"] for s in all_sig
                    if lo <= s["score"] <= hi and "bm10" in s]
            avg = sum(vs) / len(vs)
            bavg = sum(bvs2) / len(bvs2) if bvs2 else 0
            by_score[label] = {
                "count": len(vs),
                "win_rate": round(len([v for v in vs if v > 0]) / len(vs) * 100, 1),
                "avg": round(avg, 2),
                "bm": round(bavg, 2),
                "excess": round(avg - bavg, 2),
            }

    out = {
        "ok": True,
        "scanned": len(codes),
        "with_signals": len([r for r in results if r.get("signals")]),
        "total_signals": len(all_sig),
        "threshold": threshold,
        "hold_days": hold_days,
        "min_gap": min_gap,
        "start_date": start_date,
        "max_ret": max_ret,
        "stat": stat,
        "by_score": by_score,
        "elapsed": round(time.time() - t0, 1),
        "samples": sorted(all_sig, key=lambda x: -x["score"])[:50],
        "cached": False,
    }
    _CACHE.update({"ts": time.time(), "key": key, "data": out})
    return out
