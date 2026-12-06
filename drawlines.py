# -*- coding: utf-8 -*-
"""
drawlines.py —— 智能画线
================================================================
给 K 线自动生成有意义的线，而不是让用户自己瞎连：

    水平线   均线 / 布林 / 近期显著高低点 / 整数关口
    趋势线   连接最近两个显著低点（上升）或两个高点（下降），并延长到最新
    通道     线性回归中轴线 + 上下 ±2σ 平行带
    斐波那契 最近一波（最高↔最低）的 23.6% / 38.2% / 50% / 61.8% / 78.6% 回调位

x 坐标统一用 K 线在返回数组里的**索引**，前端直接用，缩放不会错位。
"""
import numpy as np
import pandas as pd

from pattern import zigzag


def _f(v, nd=2):
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return round(float(v), nd)
    except Exception:
        return None


def smart_lines(df, lookback=200, pivot_threshold=0.04):
    """返回 {dates, kline, lines:{horizontal, trend, channel, fib}, meta}"""
    d = df.tail(lookback).reset_index(drop=True)
    n = len(d)
    dates = [str(x)[:10] for x in d["date"].tolist()]
    close = d["close"].astype(float).values
    high = d["high"].astype(float).values
    low = d["low"].astype(float).values
    last = float(close[-1])

    kline = [[round(float(r["open"]), 2), round(float(r["close"]), 2),
              round(float(r["low"]), 2), round(float(r["high"]), 2)]
             for _, r in d.iterrows()]

    out = {"horizontal": [], "trend": [], "channel": None, "fib": []}

    # ---------- ① 水平线：均线 / 布林 ----------
    for col, label, kind in [("ma5", "MA5", "ma"), ("ma10", "MA10", "ma"),
                             ("ma20", "MA20", "ma"), ("ma60", "MA60", "ma"),
                             ("ma120", "MA120", "ma")]:
        if col in d.columns and not pd.isna(d[col].iloc[-1]):
            v = _f(d[col].iloc[-1])
            if v:
                out["horizontal"].append({"price": v, "label": label, "kind": kind})

    for col, label in [("boll_up", "布林上轨"), ("boll_mid", "布林中轨"), ("boll_low", "布林下轨")]:
        if col in d.columns and not pd.isna(d[col].iloc[-1]):
            v = _f(d[col].iloc[-1])
            if v:
                out["horizontal"].append({"price": v, "label": label, "kind": "boll"})

    # 近期显著高低点（近 60 天 / 120 天）
    for w, tag in [(60, "60日"), (120, "120日")]:
        seg = d.tail(min(w, n))
        hi, lo = _f(seg["high"].max()), _f(seg["low"].min())
        if hi and abs(hi / last - 1) < 0.35:
            out["horizontal"].append({"price": hi, "label": f"{tag}高点", "kind": "level"})
        if lo and abs(lo / last - 1) < 0.35:
            out["horizontal"].append({"price": lo, "label": f"{tag}低点", "kind": "level"})

    # 去重（同价位合并）并按价格排序
    seen, hz = set(), []
    for h in sorted(out["horizontal"], key=lambda x: -x["price"]):
        k = round(h["price"], 1)
        if k in seen:
            continue
        seen.add(k)
        hz.append(h)
    out["horizontal"] = hz[:12]

    # ---------- ② 趋势线：从转折点里选「触碰最多、跨度足够」的那条 ----------
    piv = zigzag(close, threshold=pivot_threshold)
    lows = [(i, p) for i, p, t in piv if t == 'L']
    highs = [(i, p) for i, p, t in piv if t == 'H']

    def best_line(pts, want_up=True, min_gap=12, max_slope_pct=1.5, tol=0.02):
        """在候选点里找最优直线：触碰点最多优先，其次跨度最大"""
        best = None
        for a in range(len(pts)):
            for b in range(a + 1, len(pts)):
                x1, y1 = pts[a]
                x2, y2 = pts[b]
                if x2 - x1 < min_gap:
                    continue
                slope = (y2 - y1) / (x2 - x1)
                if abs(slope / y1 * 100) > max_slope_pct:
                    continue
                if want_up and slope <= 0:
                    continue
                if (not want_up) and slope >= 0:
                    continue
                touch = 0
                for k in range(len(pts)):
                    x, y = pts[k]
                    if x < x1 or x > x2:
                        continue
                    pred = y1 + slope * (x - x1)
                    if pred > 0 and abs(y - pred) / pred < tol:
                        touch += 1
                score = touch * 100 + (x2 - x1)
                if best is None or score > best[0]:
                    best = (score, x1, y1, x2, y2, slope, touch)
        return best

    def to_trend(b, label, color, want_up=True):
        """趋势线：从两点向后延长，但最多延长 60 根，且不出现非正价格"""
        if not b:
            return None
        _, x1, y1, x2, y2, slope, touch = b
        end_x = x2
        for k in range(int(x2) + 1, min(n, int(x2) + 61)):
            py = y1 + slope * (k - x1)
            if py <= 0.01:
                break
            end_x = k
        y_end = y1 + slope * (end_x - x1)
        # 现价相对这条线的位置：上升线在下方=已破，下降线在上方=已突破
        now_line = y1 + slope * (n - 1 - x1)
        broken = (last < now_line * 0.985) if want_up else (last > now_line * 1.015)
        return {
            "x1": int(x1), "y1": _f(y1), "x2": int(end_x), "y2": _f(y_end),
            "label": label, "color": color,
            "slope_pct": _f(slope / y1 * 100, 3),
            "touches": int(touch),
            "from_idx": int(x1), "to_idx": int(x2),
            "value_now": _f(now_line),
            "broken": bool(broken),
        }

    # 上升趋势线找低点，下降趋势线找高点
    bl = best_line(lows, want_up=True, min_gap=10, max_slope_pct=2.0)
    t_up = to_trend(bl, "上升趋势线", "#4ade80", want_up=True)
    if t_up:
        out["trend"].append(t_up)
    bh = best_line(highs, want_up=False, min_gap=10, max_slope_pct=2.0)
    t_dn = to_trend(bh, "下降趋势线", "#f87171", want_up=False)
    if t_dn:
        out["trend"].append(t_dn)

    # ---------- ③ 通道：60 日线性回归 + ±2σ（太宽则认为参考性弱） ----------
    win = min(60, n)
    seg = d.tail(win).reset_index(drop=True)
    y = seg["close"].astype(float).values
    x = np.arange(len(y))
    if len(y) >= 20:
        coef = np.polyfit(x, y, 1)
        fit = coef[0] * x + coef[1]
        resid_std = float(np.std(y - fit))
        x_off = n - win
        width_pct = 4 * resid_std / y[-1] * 100
        out["channel"] = {
            "mid": [[int(x_off), _f(fit[0])], [n - 1, _f(fit[-1])]],
            "upper": [[int(x_off), _f(fit[0] + 2 * resid_std)], [n - 1, _f(fit[-1] + 2 * resid_std)]],
            "lower": [[int(x_off), _f(fit[0] - 2 * resid_std)], [n - 1, _f(fit[-1] - 2 * resid_std)]],
            "slope_pct": _f(coef[0] / y[0] * 100, 3),
            "width_pct": _f(width_pct, 2),
            "window": win,
            "weak": bool(width_pct > 40),
            "note": ("波动太大，通道参考性弱" if width_pct > 40 else ""),
        }

    # ---------- ④ 斐波那契（用最近 80 日波段，不用全年） ----------
    fib_win = min(80, n)
    fs = d.tail(fib_win)
    hi_i = int(fs["high"].idxmax())
    lo_i = int(fs["low"].idxmin())
    hi_p = float(fs["high"].max())
    lo_p = float(fs["low"].min())
    if hi_p > lo_p * 1.15:      # 波段幅度至少要 15% 才有意义
        if hi_i > lo_i:
            base, span, direction = hi_p, hi_p - lo_p, "上涨后回调"
        else:
            base, span, direction = lo_p, hi_p - lo_p, "下跌后反弹"
        for r in (0.236, 0.382, 0.5, 0.618, 0.786):
            price = base - span * r if hi_i > lo_i else base + span * r
            out["fib"].append({
                "price": _f(price),
                "label": f"{(r*100):.1f}%",
                "ratio": r,
            })
        out["fib"].append({"price": _f(hi_p), "label": "波段高", "ratio": 0})
        out["fib"].append({"price": _f(lo_p), "label": "波段低", "ratio": 1})
        out["fib"].sort(key=lambda x: -x["price"])
        fib_meta = {"direction": direction, "high": _f(hi_p), "low": _f(lo_p),
                    "high_idx": hi_i, "low_idx": lo_i, "window": fib_win}
    else:
        fib_meta = None

    return {
        "ok": True,
        "dates": dates,
        "kline": kline,
        "volume": [int(v) if v == v else None for v in d["volume"].tolist()],
        "current": _f(last),
        "lines": out,
        "pivots": [{"idx": int(i), "price": _f(p), "type": t} for i, p, t in piv],
        "fib_meta": fib_meta if out["fib"] else None,
        "note": "线由算法自动生成：均线/布林取最新值，趋势线连最近两个转折点，"
                "通道用 120 日线性回归 ±2σ，斐波那契取最近 150 日波段",
    }
