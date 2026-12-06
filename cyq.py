# -*- coding: utf-8 -*-
"""
cyq.py —— 筹码分布（CYQ / 成本分布）
================================================================
回答一个散户最关心但最难算的问题：
    「上方套牢盘有多重？主力成本区在哪？我现在是获利盘还是套牢盘？」

算法（经典筹码分布理论）：
    逐日滚动，每天做两件事：
      ① 所有历史筹码按 (1 − 当日换手率) 衰减   ← 老筹码被换手掉
      ② 新增筹码 = 当日换手率，按**三角形分布**铺到 [low, high] 区间
         （峰值在均价，因为当日成交集中在均价附近）

    跑完全部历史，得到当前价位的筹码堆积。

关键输出：
    平均成本      所有筹码的价格加权平均
    获利盘比例    成本低于现价的筹码占比
    90% 成本区间  5% 分位 ~ 95% 分位（大部分人的成本集中在这里）
    集中度        区间宽度 / 平均成本，越小越集中
    筹码峰        堆积最高的几个价位（主力成本区 / 套牢区）

⚠️ 依赖换手率（turnover）。腾讯源提供，新浪源没有 —— 没有时用成交量近似，
   精度会下降，结果里会标注。
"""

import numpy as np
import pandas as pd


def _get_turnover(row, vol_ma, has_turnover):
    """取当日换手率（小数）。没有换手率时用成交量/均值近似。"""
    if has_turnover:
        r = row.get("turnover")
        if r is not None and not (isinstance(r, float) and np.isnan(r)) and r > 0:
            return float(r)
    # 兜底：用相对成交量估一个换手率（假设均量对应 2% 换手）
    v = float(row.get("volume") or 0)
    if vol_ma > 0 and v > 0:
        return float(min(0.5, v / vol_ma * 0.02))
    return 0.02


def compute_chips(df: pd.DataFrame, bins: int = 240, lookback: int = 500) -> dict:
    """计算筹码分布。

    Args:
        df: 含 date/open/high/low/close/volume(/turnover) 的日线
        bins: 价格分箱数（越大多精度越高，240 约等于 0.4% 一格）
        lookback: 只用最近多少个交易日计算（太早的筹码早被换手掉了）

    Returns:
        dict: prices, chips, 以及各项统计
    """
    d = df.tail(lookback).reset_index(drop=True)
    if len(d) < 30:
        return {"ok": False, "error": "数据不足 30 天，无法计算筹码分布"}

    for c in ("open", "high", "low", "close", "volume"):
        if c not in d.columns:
            return {"ok": False, "error": f"缺少 {c} 列"}

    has_turnover = "turnover" in d.columns and d["turnover"].notna().sum() > len(d) * 0.5
    vol_ma = float(d["volume"].tail(60).mean()) if "volume" in d.columns else 0

    last = float(d["close"].iloc[-1])
    lo_all = float(d["low"].min())
    hi_all = float(d["high"].max())
    if hi_all <= lo_all:
        return {"ok": False, "error": "价格区间异常"}

    prices = np.linspace(lo_all, hi_all, bins)
    chips = np.zeros(bins)
    step = prices[1] - prices[0]

    for _, row in d.iterrows():
        r = _get_turnover(row, vol_ma, has_turnover)
        r = max(1e-4, min(0.6, r))

        # ① 历史筹码衰减
        chips *= (1.0 - r)

        # ② 新增筹码按三角形铺到当日 [low, high]
        lo, hi = float(row["low"]), float(row["high"])
        avg = (hi + lo + float(row["close"])) / 3.0
        mask = (prices >= lo - step / 2) & (prices <= hi + step / 2)

        if not mask.any():
            # 一字板：全给收盘价那一格
            idx = int(np.abs(prices - float(row["close"])).argmin())
            chips[idx] += r
            continue

        seg = prices[mask]
        if hi - lo > step:
            left = np.clip(1 - (avg - seg) / (avg - lo + 1e-9) * 0.55, 0.02, 1)
            right = np.clip(1 - (seg - avg) / (hi - avg + 1e-9) * 0.55, 0.02, 1)
            w = np.where(seg <= avg, left, right)
        else:
            w = np.ones_like(seg)
        w = w / w.sum()
        chips[mask] += r * w

    total = chips.sum()
    if total <= 0:
        return {"ok": False, "error": "筹码计算失败（换手率异常）"}
    chips = chips / total

    # ── 统计 ──
    avg_cost = float((prices * chips).sum())

    # 获利盘：成本低于现价的筹码
    profit_ratio = float(chips[prices < last].sum())
    trapped_ratio = 1.0 - profit_ratio

    # 分位（从低到高累加）
    cum = np.cumsum(chips)
    def q(p):
        idx = int(np.searchsorted(cum, p))
        idx = min(max(idx, 0), len(prices) - 1)
        return float(prices[idx])

    p05, p25, p50, p75, p95 = q(0.05), q(0.25), q(0.50), q(0.75), q(0.95)
    band90 = (p95 - p05)
    concentration = band90 / avg_cost * 100 if avg_cost else 0

    # 筹码峰：局部极大值，取前 5 个
    peaks = []
    for i in range(2, len(chips) - 2):
        if chips[i] > chips[i - 1] and chips[i] > chips[i + 1] \
                and chips[i] > chips[i - 2] and chips[i] > chips[i + 2]:
            peaks.append((float(prices[i]), float(chips[i])))
    peaks.sort(key=lambda x: -x[1])
    top_peaks = [{"price": round(p, 2), "weight": round(w * 100, 2)} for p, w in peaks[:5]]

    # 找到当前价附近最近的峰（判断是否在密集区）
    near_peak = None
    if peaks:
        near = min(peaks, key=lambda x: abs(x[0] - last))
        near_peak = {"price": round(near[0], 2), "weight": round(near[1] * 100, 2),
                     "distance_pct": round((near[0] / last - 1) * 100, 2)}

    # 上方 / 下方 套牢与支撑的强弱
    above = chips[prices > last * 1.02].sum()   # 现价上方 2% 以外的筹码（压力）
    below = chips[prices < last * 0.98].sum()   # 现价下方 2% 以外的筹码（支撑）

    # 结论
    if profit_ratio > 0.8:
        verdict = f"获利盘 {profit_ratio*100:.0f}%，绝大多数人赚钱 —— 上方抛压小，但一旦回落容易引发获利了结"
    elif profit_ratio > 0.5:
        verdict = f"获利盘 {profit_ratio*100:.0f}%，多空大致平衡"
    elif profit_ratio > 0.2:
        verdict = f"获利盘仅 {profit_ratio*100:.0f}%，{trapped_ratio*100:.0f}% 的人被套 —— 上方每涨一点都有解套盘卖出"
    else:
        verdict = f"获利盘 {profit_ratio*100:.0f}%，几乎全员套牢 —— 反弹到密集成本区会遇到强烈抛压"

    return {
        "ok": True,
        "has_turnover": bool(has_turnover),
        "lookback": len(d),
        "current": round(last, 2),
        "avg_cost": round(avg_cost, 2),
        "profit_ratio": round(profit_ratio * 100, 2),
        "trapped_ratio": round(trapped_ratio * 100, 2),
        "p05": round(p05, 2), "p25": round(p25, 2), "p50": round(p50, 2),
        "p75": round(p75, 2), "p95": round(p95, 2),
        "band90": [round(p05, 2), round(p95, 2)],
        "band90_pct": round(band90 / avg_cost * 100, 2) if avg_cost else 0,
        "concentration": round(concentration, 2),
        "peaks": top_peaks,
        "near_peak": near_peak,
        "above_pressure": round(float(above) * 100, 2),
        "below_support": round(float(below) * 100, 2),
        "verdict": verdict,
        # 画图用：只保留筹码占比 >0.03% 的区间（否则 Y 轴被极值拉得没法看）
        "prices": _slim(prices, chips, 0.0003),
        "chips": _slim_chips(prices, chips, 0.0003),
    }


def _slim(prices, chips, thr):
    """只返回筹码占比超过 thr 的价格区间（压缩到 120 点）"""
    valid = chips >= thr
    if not valid.any():
        valid = chips >= chips.max() * 0.01
    lo = int(np.argmax(valid))
    hi = len(valid) - int(np.argmax(valid[::-1]))
    seg_p = prices[lo:hi]
    step = max(1, len(seg_p) // 120)
    return [round(float(p), 2) for p in seg_p[::step]]


def _slim_chips(prices, chips, thr):
    valid = chips >= thr
    if not valid.any():
        valid = chips >= chips.max() * 0.01
    lo = int(np.argmax(valid))
    hi = len(valid) - int(np.argmax(valid[::-1]))
    seg_c = chips[lo:hi]
    step = max(1, len(seg_c) // 120)
    return [round(float(c) * 100, 3) for c in seg_c[::step]]


def cost_zones(result: dict, n: int = 3) -> list:
    """把 90% 成本区间切成几段，标出"密集区/稀疏区"，方便判断压力支撑强弱"""
    if not result.get("ok"):
        return []
    lo, hi = result["band90"]
    if hi <= lo:
        return []
    step = (hi - lo) / n
    zones = []
    prices = result["prices"]
    chips = result["chips"]
    for i in range(n):
        a, b = lo + step * i, lo + step * (i + 1)
        w = sum(c for p, c in zip(prices, chips) if a <= p < b)
        zones.append({
            "range": f"{a:.2f} ~ {b:.2f}",
            "weight": round(w, 2),
            "level": "密集" if w > 33 else "中等" if w > 20 else "稀疏",
        })
    zones.sort(key=lambda x: -x["weight"])
    return zones
