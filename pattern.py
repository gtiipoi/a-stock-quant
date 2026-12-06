# -*- coding: utf-8 -*-
"""
pattern.py —— K线形态识别 + 全局交叉验证
================================================================
思路：形态学本身主观，光看"像不像 W 底"没有意义。
      所以分两层：
        第一层：几何算法识别形态（可解释、可复现）
        第二层：用**六个互不相关的维度**去验证它，形态分 × 验证分 = 综合置信度

识别的形态（6 种）：
    W底（双底）      M头（双顶）
    头肩底            头肩顶
    箱体震荡          三角收敛

验证维度（六路信息，缺一不可）：
    ① 量能配合   形态形成过程的成交量是否支持（缩量筑底 / 放量突破）
    ② 指标共振   RSI / MACD / 均线排列是否与形态方向一致
    ③ 资金验证   主力资金近 5/20 日方向（真实资金流数据）
    ④ 大盘环境   上证指数所处位置与趋势
    ⑤ 相对强弱   个股 vs 大盘近 20 日超额
    ⑥ 位置高低   形态出现在历史区间什么位置（低位反转 vs 高位诱多）

用法：
    from pattern import scan_patterns
    r = scan_patterns(df, market_df=..., fund=...)
"""
import numpy as np
import pandas as pd


# ---------------- 工具：ZigZag 转折点 ----------------
def zigzag(prices, threshold=0.03, dates=None):
    """把价格序列简化成转折点序列 [(idx, price, 'H'|'L')]。
    threshold：反向变动超过该比例才确认转折（默认 3%）。
    """
    p = np.asarray(prices, dtype=float)
    n = len(p)
    if n < 5:
        return []

    pivots = []
    trend = 0          # 1 上升 / -1 下降 / 0 未定
    ext_i, ext_p = 0, p[0]

    for i in range(1, n):
        if trend >= 0:
            if p[i] >= ext_p:
                ext_i, ext_p = i, p[i]
            elif p[i] <= ext_p * (1 - threshold):
                if trend == 1 and ext_i > 0:
                    pivots.append((ext_i, ext_p, 'H'))
                trend = -1
                ext_i, ext_p = i, p[i]
        if trend <= 0:
            if p[i] <= ext_p:
                ext_i, ext_p = i, p[i]
            elif p[i] >= ext_p * (1 + threshold):
                if trend == -1 and ext_i > 0:
                    pivots.append((ext_i, ext_p, 'L'))
                trend = 1
                ext_i, ext_p = i, p[i]

    # 补上最后一个未确认的转折
    if trend == 1:
        pivots.append((ext_i, ext_p, 'H'))
    elif trend == -1:
        pivots.append((ext_i, ext_p, 'L'))
    # 去重保序
    out, seen = [], set()
    for pv in pivots:
        if pv[0] not in seen:
            seen.add(pv[0])
            out.append(pv)
    return out


def _near(a, b, tol=0.035):
    """两个价格是否接近（默认 3.5%）"""
    if not a or not b:
        return False
    return abs(a - b) / max(a, b) <= tol


# ---------------- 形态识别 ----------------
def detect_patterns(df, lookback=150):
    """返回识别到的形态列表（按完成度排序）"""
    d = df.tail(lookback).reset_index(drop=True)
    if len(d) < 40:
        return []

    close = d["close"].astype(float).values
    high = d["high"].astype(float).values
    low = d["low"].astype(float).values
    dates = [str(x)[:10] for x in d["date"].tolist()]
    vol = d["volume"].astype(float).values if "volume" in d.columns else np.ones(len(d))
    last = float(close[-1])

    piv = zigzag(close, threshold=0.03)
    if len(piv) < 3:
        return []

    out = []

    def pts_desc(sub):
        return [{"date": dates[i], "price": round(float(p), 2),
                 "type": ("高点" if t == 'H' else "低点")} for i, p, t in sub]

    # ---------- W 底（双底）----------
    # 取最后两个 L，且中间夹一个 H
    for k in range(len(piv) - 1, 1, -1):
        if piv[k][2] == 'L' and piv[k - 1][2] == 'H' and piv[k - 2][2] == 'L':
            l1, h, l2 = piv[k - 2], piv[k - 1], piv[k]
            gap_pct = abs(l1[1] - l2[1]) / max(l1[1], l2[1]) * 100
            if not _near(l1[1], l2[1], 0.08):
                continue
            if h[1] < max(l1[1], l2[1]) * 1.02:
                continue
            if h[0] - l1[0] < 1 or l2[0] - h[0] < 1:
                continue
            neck = h[1]
            broke = last > neck
            # 间隔太短（<3天）的小双底，必须已经确认突破才报，否则是噪音
            if (h[0] - l1[0] < 3 or l2[0] - h[0] < 3) and last < neck * 1.05:
                continue
            progress = (last - min(l1[1], l2[1])) / (neck - min(l1[1], l2[1])) if neck > min(l1[1], l2[1]) else 0
            height = neck - min(l1[1], l2[1])
            out.append({
                "type": "w_bottom", "name": "W底（双底）", "bias": "看多",
                "status": "已突破颈线" if broke else ("接近颈线" if last > neck * 0.98 else "形成中"),
                "neckline": round(neck, 2),
                "target": round(neck + height, 2),
                "stop": round(min(l1[1], l2[1]) * 0.97, 2),
                "start": dates[l1[0]], "end": dates[-1],
                "points": pts_desc([l1, h, l2]),
                "progress": round(max(0, min(1.2, progress)), 2),
                "gap_pct": round(gap_pct, 1),
                "desc": ("两个低点价位接近" if gap_pct < 4 else
                         "两个底相差 " + str(round(gap_pct, 1)) + "%（不等高，但结构成立）")
                        + "，中间反弹出一个高点（颈线）。站上颈线视为形态成立，量出高度即目标涨幅。",
            })
            break

    # ---------- M 头（双顶）----------
    for k in range(len(piv) - 1, 1, -1):
        if piv[k][2] == 'H' and piv[k - 1][2] == 'L' and piv[k - 2][2] == 'H':
            h1, m_, h2 = piv[k - 2], piv[k - 1], piv[k]
            gap_pct = abs(h1[1] - h2[1]) / max(h1[1], h2[1]) * 100
            if not _near(h1[1], h2[1], 0.08):
                continue
            if m_[1] > min(h1[1], h2[1]) * 0.98:
                continue
            if m_[0] - h1[0] < 1 or h2[0] - m_[0] < 1:
                continue
            neck = m_[1]
            broke = last < neck
            # 间隔太短的，必须已跌破确认
            if (m_[0] - h1[0] < 3 or h2[0] - m_[0] < 3) and last > neck * 0.95:
                continue
            progress = (max(h1[1], h2[1]) - last) / (max(h1[1], h2[1]) - neck) if max(h1[1], h2[1]) > neck else 0
            height = max(h1[1], h2[1]) - neck
            out.append({
                "type": "m_top", "name": "M头（双顶）", "bias": "看空",
                "status": "已跌破颈线" if broke else ("接近颈线" if last < neck * 1.02 else "形成中"),
                "neckline": round(neck, 2),
                "target": round(neck - height, 2),
                "stop": round(max(h1[1], h2[1]) * 1.03, 2),
                "start": dates[h1[0]], "end": dates[-1],
                "points": pts_desc([h1, m_, h2]),
                "progress": round(max(0, min(1.2, progress)), 2),
                "gap_pct": round(gap_pct, 1),
                "desc": ("两个高点价位接近" if gap_pct < 4 else
                         "两个顶相差 " + str(round(gap_pct, 1)) + "%")
                        + "，中间回落出一个低点（颈线）。跌破颈线视为形态成立，量出高度即目标跌幅。",
            })
            break

    # ---------- 头肩底 ----------
    for k in range(len(piv) - 1, 3, -1):
        if [piv[j][2] for j in range(k - 4, k + 1)] == ['L', 'H', 'L', 'H', 'L']:
            ls, n1, head, n2, rs = [piv[j] for j in range(k - 4, k + 1)]
            if not _near(ls[1], rs[1], 0.08):
                continue
            if head[1] >= min(ls[1], rs[1]) * 0.98:
                continue
            neck = max(n1[1], n2[1])
            broke = last > neck
            height = neck - head[1]
            out.append({
                "type": "hs_bottom", "name": "头肩底", "bias": "看多",
                "status": "已突破颈线" if broke else "形成中",
                "neckline": round(neck, 2),
                "target": round(neck + height, 2),
                "stop": round(head[1] * 0.97, 2),
                "start": dates[ls[0]], "end": dates[-1],
                "points": pts_desc([ls, n1, head, n2, rs]),
                "progress": round(max(0, min(1.2, (last - head[1]) / height)) if height > 0 else 0, 2),
                "desc": "左肩—头—右肩三个低点，头部最低且两肩接近。"
                        "突破两肩之间的颈线视为成立，可靠度通常高于 W 底。",
            })
            break

    # ---------- 头肩顶 ----------
    for k in range(len(piv) - 1, 3, -1):
        if [piv[j][2] for j in range(k - 4, k + 1)] == ['H', 'L', 'H', 'L', 'H']:
            ls, n1, head, n2, rs = [piv[j] for j in range(k - 4, k + 1)]
            if not _near(ls[1], rs[1], 0.08):
                continue
            if head[1] <= max(ls[1], rs[1]) * 1.02:
                continue
            neck = min(n1[1], n2[1])
            broke = last < neck
            height = head[1] - neck
            out.append({
                "type": "hs_top", "name": "头肩顶", "bias": "看空",
                "status": "已跌破颈线" if broke else "形成中",
                "neckline": round(neck, 2),
                "target": round(neck - height, 2),
                "stop": round(head[1] * 1.03, 2),
                "start": dates[ls[0]], "end": dates[-1],
                "points": pts_desc([ls, n1, head, n2, rs]),
                "progress": round(max(0, min(1.2, (head[1] - last) / height)) if height > 0 else 0, 2),
                "desc": "左肩—头—右肩三个高点，头部最高且两肩接近。"
                        "跌破颈线视为成立，是常见的顶部反转形态。",
            })
            break

    # ---------- 箱体震荡 ----------
    seg = d.tail(60)
    hi60, lo60 = float(seg["high"].max()), float(seg["low"].min())
    rng = (hi60 - lo60) / lo60 if lo60 else 1
    if 0.03 < rng < 0.16:
        mid = (hi60 + lo60) / 2
        touches_h = int((seg["high"] > hi60 * 0.985).sum())
        touches_l = int((seg["low"] < lo60 * 1.015).sum())
        if touches_h >= 2 and touches_l >= 2:
            out.append({
                "type": "box", "name": "箱体震荡", "bias": "中性",
                "status": f"在 {round(lo60,2)} ~ {round(hi60,2)} 之间反复",
                "neckline": round(hi60, 2),
                "target": round(hi60 + (hi60 - lo60), 2),
                "stop": round(lo60 * 0.98, 2),
                "start": str(seg["date"].iloc[0])[:10], "end": dates[-1],
                "points": [{"date": str(seg["date"].iloc[0])[:10], "price": round(hi60, 2), "type": "箱顶"},
                           {"date": str(seg["date"].iloc[-1])[:10], "price": round(lo60, 2), "type": "箱底"}],
                "progress": round((last - lo60) / (hi60 - lo60), 2) if hi60 > lo60 else 0.5,
                "desc": "近 60 天在一个区间内反复，上沿是压力、下沿是支撑。"
                        "突破任一边界才有方向，区间内适合高抛低吸而不是追。",
            })

    # ---------- 三角收敛 ----------
    if len(piv) >= 4:
        last4 = piv[-4:]
        highs = [p for p in last4 if p[2] == 'H']
        lows = [p for p in last4 if p[2] == 'L']
        if len(highs) >= 2 and len(lows) >= 2:
            h_slope = highs[-1][1] - highs[0][1]
            l_slope = lows[-1][1] - lows[0][1]
            if h_slope < 0 and l_slope > 0:
                out.append({
                    "type": "triangle", "name": "三角收敛", "bias": "中性",
                    "status": "高低点同时收窄，等待方向选择",
                    "neckline": round(highs[-1][1], 2),
                    "target": round(last + (max(highs[0][1] - lows[0][1], 0) * 0.6), 2),
                    "stop": round(lows[-1][1] * 0.97, 2),
                    "start": dates[last4[0][0]], "end": dates[-1],
                    "points": pts_desc(last4),
                    "progress": 0.5,
                    "desc": "高点越来越低、低点越来越高，波动收敛。"
                            "方向未定，突破上沿看多、跌破下沿看空。",
                })

    return out


# ---------------- 全局交叉验证 ----------------
def verify_pattern(df, pat, market_df=None, fund=None, name="", industry=""):
    """六路信息验证一个形态，返回逐项结论 + 加权分"""
    d = df.copy()
    last = float(d["close"].iloc[-1])
    checks = []
    total = 0.0
    max_total = 0.0

    def add(name_, weight, passed, detail, neutral=False):
        nonlocal total, max_total
        max_total += weight
        if neutral:
            total += weight * 0.5
            checks.append({"name": name_, "pass": None, "detail": detail,
                           "weight": weight, "got": round(weight * 0.5, 1)})
        else:
            got = weight if passed else 0
            total += got
            checks.append({"name": name_, "pass": bool(passed), "detail": detail,
                           "weight": weight, "got": round(got, 1)})

    bullish = pat["bias"] == "看多"
    bearish = pat["bias"] == "看空"

    # ① 形态完成度（权重最高）
    prog = pat.get("progress", 0)
    done = (bullish and prog >= 1.0) or (bearish and prog >= 1.0)
    near = prog >= 0.85
    add("形态完成度", 30, done,
        f"{pat['status']}（完成度 {int(min(prog,1)*100)}%）" if not done else f"{pat['status']}，形态已确认",
        neutral=(not done and near))

    # ② 量能配合
    vol = d["volume"].astype(float)
    v5, v20 = float(vol.tail(5).mean()), float(vol.tail(20).mean())
    ratio = v5 / v20 if v20 else 1
    if bullish:
        ok = ratio >= 1.0
        detail = f"近 5 日量能是 20 日均量的 {ratio:.2f} 倍" + ("，有放量配合" if ok else "，突破缺乏量能")
    elif bearish:
        ok = True
        detail = f"近 5 日量能是 20 日均量的 {ratio:.2f} 倍（下跌不需要放量确认）"
    else:
        ok = abs(ratio - 1) < 0.3
        detail = f"量能 {ratio:.2f} 倍，{'平稳符合震荡' if ok else '量能异常，箱体可能被打破'}"
    add("量能配合", 15, ok, detail)

    # ③ 指标共振
    r = d.iloc[-1]
    agree = []
    disagree = []
    if "dif" in d.columns and "dea" in d.columns:
        macd_up = float(r["dif"]) > float(r["dea"])
        (agree if (macd_up == bullish) else disagree).append("MACD" + ("金叉" if macd_up else "死叉"))
    if "rsi" in d.columns:
        rsi = float(r["rsi"])
        rsi_ok = (rsi < 70) if bullish else (rsi > 30)
        (agree if rsi_ok else disagree).append(f"RSI {rsi:.0f}")
    if "ma20" in d.columns:
        above = last > float(r["ma20"])
        (agree if (above == bullish) else disagree).append("站上MA20" if above else "跌破MA20")
    ok3 = len(agree) >= len(disagree)
    add("指标共振", 15, ok3,
        "、".join(agree) + ("；不一致：" + "、".join(disagree) if disagree else "") or "指标数据不足")

    # ④ 资金验证
    if fund and fund.get("available"):
        n5 = fund.get("net_5d")
        if n5 is not None:
            ok4 = (n5 > 0) if bullish else (n5 < 0) if bearish else abs(n5) < 1
            add("资金验证", 15, ok4,
                f"主力资金近 5 日 {'净流入' if n5 > 0 else '净流出'} {abs(n5):.2f} 亿")
        else:
            add("资金验证", 15, False, "资金数据缺失", neutral=True)
    else:
        add("资金验证", 15, False, "主力资金接口暂不可用（限流）", neutral=True)

    # ⑤ 大盘环境
    if market_df is not None and len(market_df) > 25:
        mc = market_df["close"].astype(float)
        m_chg = float(mc.iloc[-1] / mc.iloc[-21] - 1) * 100
        m_ma20 = float(mc.tail(20).mean())
        m_above = float(mc.iloc[-1]) > m_ma20
        if bullish:
            ok5 = m_chg > -2
            d5 = f"上证近 20 日 {m_chg:+.1f}%，{'在 MA20 上方' if m_above else '在 MA20 下方'}"
        elif bearish:
            ok5 = m_chg < 2
            d5 = f"上证近 20 日 {m_chg:+.1f}%，{'在 MA20 上方' if m_above else '在 MA20 下方'}"
        else:
            ok5 = abs(m_chg) < 5
            d5 = f"上证近 20 日 {m_chg:+.1f}%，{'震荡为主' if ok5 else '大盘单边，箱体容易失效'}"
        add("大盘环境", 10, ok5, d5)
    else:
        add("大盘环境", 10, False, "大盘数据缺失", neutral=True)

    # ⑥ 相对强弱
    if market_df is not None and len(market_df) > 25:
        s_chg = float(d["close"].iloc[-1] / d["close"].iloc[-21] - 1) * 100
        m_chg = float(market_df["close"].iloc[-1] / market_df["close"].iloc[-21] - 1) * 100
        excess = s_chg - m_chg
        ok6 = (excess > 0) if bullish else (excess < 0) if bearish else abs(excess) < 5
        add("相对强弱", 10, ok6,
            f"个股 20 日 {s_chg:+.1f}% vs 大盘 {m_chg:+.1f}%，超额 {excess:+.1f}%")
    else:
        add("相对强弱", 10, False, "缺少对照数据", neutral=True)

    # ⑦ 位置高低
    hi250 = float(d["high"].tail(250).max())
    lo250 = float(d["low"].tail(250).min())
    pos = (last - lo250) / (hi250 - lo250) * 100 if hi250 > lo250 else 50
    if bullish:
        ok7 = pos < 75
        d7 = f"处在近一年区间的 {pos:.0f}% 位置" + ("，低位反转更有意义" if ok7 else "，高位形态需防诱多")
    elif bearish:
        ok7 = pos > 25
        d7 = f"处在近一年区间的 {pos:.0f}% 位置" + ("，高位见顶更可靠" if ok7 else "，低位下跌空间有限")
    else:
        ok7 = True
        d7 = f"处在近一年区间的 {pos:.0f}% 位置"
    add("位置高低", 5, ok7, d7)

    pct = round(total / max_total * 100, 1) if max_total else 0
    if pct >= 75:
        level, verdict = "high", "多路信息互相印证，形态可信度较高"
    elif pct >= 55:
        level, verdict = "mid", "部分信息支持，可以关注但别重仓押注"
    elif pct >= 35:
        level, verdict = "low", "信息不一致，形态存疑，别按形态操作"
    else:
        level, verdict = "bad", "多数维度不支持，这个形态大概率是假的"

    return {
        "confidence": pct,
        "level": level,
        "verdict": verdict,
        "checks": checks,
        "position_pct": round(pos, 1),
    }


def scan_patterns(df, market_df=None, fund=None, name="", industry=""):
    """主入口：识别形态 + 逐项验证，返回可直接展示的结构"""
    # ── K 线形态层（TA-Lib，单根/两三根 K 线）──
    try:
        from candlestick import detect_candlesticks, candlestick_summary
        cs = detect_candlesticks(df)
        cs_sum = candlestick_summary(cs)
    except Exception as e:
        cs = {"signals": [], "note": f"K线形态模块不可用: {e}", "has_talib": False}
        cs_sum = {"bias": "中性", "text": "K线形态模块不可用", "valid_count": 0}

    pats = detect_patterns(df)
    if not pats:
        return {
            "ok": True,
            "found": False,
            "patterns": [],
            "candlesticks": cs,
            "candlestick_summary": cs_sum,
            "note": "近期没有识别出经典大形态（W底/M头/头肩/箱体/三角），"
                    "可能处于无结构波动中 —— 没有形态也是一种信息，不要硬找。"
                    + ("（但有小级别 K 线形态信号，见下方）" if cs.get("signals") else ""),
        }

    result = []
    last_price = float(df["close"].iloc[-1])
    for p in pats:
        v = verify_pattern(df, p, market_df=market_df, fund=fund, name=name, industry=industry)
        item = dict(p)
        item.update(v)
        # 形态是否已经兑现（价格早就走完目标）
        tgt = p.get("target")
        if tgt:
            if p["bias"] == "看多" and last_price > tgt * 1.03:
                item["realized"] = True
                item["realized_note"] = f"价格已到 {last_price:.2f}，超过形态目标 {tgt}，这一波基本走完了"
            elif p["bias"] == "看空" and last_price < tgt * 0.97:
                item["realized"] = True
                item["realized_note"] = f"价格已到 {last_price:.2f}，跌破形态目标 {tgt}，这一波基本走完了"
            else:
                item["realized"] = False
        result.append(item)

    result.sort(key=lambda x: -x["confidence"])

    # 收敛：同类型只留最高分，过滤可信度 <50 的，最多 3 个
    seen_type, kept = set(), []
    for r in result:
        if r["type"] in seen_type:
            continue
        seen_type.add(r["type"])
        kept.append(r)
    strong = [r for r in kept if r["confidence"] >= 50]
    if strong:
        result = strong[:3]
    else:
        result = kept[:1]          # 全都不够可信，至少留一个让人知道"有但不靠谱"

    all_done = all(r.get("realized") for r in result)
    note = ("形态由几何算法识别，可信度由六路信息加权得出；任何单一维度都不足以下结论。")
    if all_done:
        note = ("识别到的形态都已经走完（价格已越过目标位）—— "
                "它们解释了过去这段走势，但不能当作现在的入场依据。"
                "此时应等新的结构形成，或改用交易计划/资金面判断。")
    return {
        "ok": True,
        "found": True,
        "patterns": result,
        "primary": result[0],
        "all_realized": all_done,
        "candlesticks": cs,
        "candlestick_summary": cs_sum,
        "note": note,
    }
