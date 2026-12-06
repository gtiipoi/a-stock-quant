# -*- coding: utf-8 -*-
"""
candlestick.py —— K线形态（TA-Lib 增强层）
================================================================
TA-Lib 有 60+ 个 CDLxxx 形态函数，但直接全用会淹在噪音里：
    实测 002943 近 1929 天 —— 纺锤线出现 390 次（20%），腰带线 322 次，
    这种高频形态单独出现没有任何信息量。

所以这里做三件事：
    ① 只保留低频、有意义的形态（频率 <15%）
    ② 结合位置判断（低位看多形态才有意义，高位看空形态才可靠）
    ③ 结合量能（形态日放量 = 有效，缩量 = 假动作）

输出的是"值得看一眼的形态"，不是"今天有什么形态"。
"""

import numpy as np
import pandas as pd

try:
    import talib
    HAS_TALIB = True
except Exception:
    HAS_TALIB = False


# 保留的形态：(TA-Lib 函数名, 中文名, 方向, 频率上限)
# 频率上限用于过滤噪音 —— 超过这条线说明该形态太常见，没有信息量
MEANINGFUL = [
    # ── 单根反转（最常用）──
    ("CDLHAMMER", "锤头线", "看多", 0.05),
    ("CDLINVERTEDHAMMER", "倒锤头", "看多", 0.05),
    ("CDLHANGINGMAN", "上吊线", "看空", 0.05),
    ("CDLSHOOTINGSTAR", "射击之星", "看空", 0.05),
    ("CDLDRAGONFLYDOJI", "蜻蜓十字", "看多", 0.04),
    ("CDLGRAVESTONEDOJI", "墓碑十字", "看空", 0.04),
    ("CDLTAKURI", "探底针", "看多", 0.05),
    ("CDLMARUBOZU", "光头光脚", "双向", 0.15),
    ("CDLCLOSINGMARUBOZU", "收盘缺影线", "双向", 0.12),
    # ── 两根组合 ──
    ("CDLENGULFING", "吞没形态", "双向", 0.20),
    ("CDLPIERCING", "刺透", "看多", 0.08),
    ("CDLDARKCLOUDCOVER", "乌云盖顶", "看空", 0.08),
    ("CDLHARAMI", "孕线", "双向", 0.15),
    ("CDLHARAMICROSS", "十字孕线", "双向", 0.10),
    ("CDLCOUNTERATTACK", "反击线", "双向", 0.10),
    ("CDLMATCHINGLOW", "相同低价", "看多", 0.05),
    ("CDLSEPARATINGLINES", "分离线", "双向", 0.10),
    ("CDLINNECK", "颈内线", "看空", 0.06),
    ("CDLONNECK", "颈上线", "看空", 0.06),
    ("CDLTHRUSTING", "插入", "看空", 0.06),
    # ── 三根组合 ──
    ("CDLMORNINGSTAR", "早晨之星", "看多", 0.05),
    ("CDLEVENINGSTAR", "黄昏之星", "看空", 0.05),
    ("CDL3WHITESOLDIERS", "三白兵", "看多", 0.05),
    ("CDL3BLACKCROWS", "三只乌鸦", "看空", 0.05),
    ("CDL2CROWS", "两只乌鸦", "看空", 0.05),
    ("CDLUPSIDEGAP2CROWS", "向上跳空两只乌鸦", "看空", 0.03),
    ("CDL3LINESTRIKE", "三线打击", "看空", 0.04),
    ("CDL3INSIDE", "三内部", "双向", 0.08),
    ("CDL3OUTSIDE", "三外部", "双向", 0.08),
    ("CDLABANDONEDBABY", "弃婴", "双向", 0.03),
    ("CDLUNIQUE3RIVER", "奇特三河床", "看多", 0.03),
    ("CDLTRISTAR", "三星", "双向", 0.02),
    # ── 结构/延续 ──
    ("CDLHIKKAKE", "陷阱", "双向", 0.06),
    ("CDLHIKKAKEMOD", "修正陷阱", "双向", 0.05),
    ("CDLSTALLEDPATTERN", "停顿形态", "看空", 0.04),
    ("CDLADVANCEBLOCK", "大敌当前", "看空", 0.04),
    ("CDLBREAKAWAY", "脱离", "双向", 0.03),
    ("CDLKICKING", "反冲形态", "双向", 0.03),
    ("CDLHIGHWAVE", "风高浪大", "双向", 0.10),
]

# 明确排除的噪音形态（单独出现没意义）
NOISY = {"CDLSPINNINGTOP": "纺锤线", "CDLDOJI": "十字星", "CDLBELTHOLD": "腰带线",
         "CDLLONGLEGGEDDOJI": "长脚十字", "CDLDOJISTAR": "十字星形态"}


def detect_candlesticks(df, recent_days=10, lookback=250):
    """识别最近的单根/多根 K 线形态，带位置与量能过滤。

    Args:
        df: 含 open/high/low/close/volume/date 的 DataFrame
        recent_days: 只看最近多少个交易日的信号
        lookback: 用多少天历史计算形态出现频率（过滤噪音）

    Returns:
        dict: {signals: [...], freq_filtered: [...], has_talib: bool, note: str}
    """
    if not HAS_TALIB:
        return {"signals": [], "freq_filtered": [], "has_talib": False,
                "note": "TA-Lib 未安装，跳过 K 线形态识别"}

    d = df.tail(max(lookback, recent_days + 5)).reset_index(drop=True)
    if len(d) < 30:
        return {"signals": [], "freq_filtered": [], "has_talib": True, "note": "数据不足 30 天"}

    o = d["open"].astype(float).values
    h = d["high"].astype(float).values
    l = d["low"].astype(float).values
    c = d["close"].astype(float).values
    v = d["volume"].astype(float).values if "volume" in d.columns else np.ones(len(d))
    dates = [str(x)[:10] for x in d["date"].tolist()]
    n = len(d)
    last = float(c[-1])

    # 位置参考
    hi250 = float(d["high"].max())
    lo250 = float(d["low"].min())
    pos = (last - lo250) / (hi250 - lo250) * 100 if hi250 > lo250 else 50
    vma20 = float(np.mean(v[-21:-1])) if n > 21 else float(np.mean(v))

    signals = []
    filtered = []

    for key, cn, bias, max_freq in MEANINGFUL:
        fn = getattr(talib, key, None)
        if fn is None:
            continue
        try:
            res = fn(o, h, l, c)
        except Exception:
            continue
        freq = float((res != 0).sum()) / n
        if freq > max_freq:
            filtered.append({"name": cn, "freq": round(freq * 100, 1), "reason": "出现太频繁"})
            continue

        for i in range(n - recent_days, n):
            val = res[i]
            if val == 0:
                continue
            # 方向
            if bias == "双向":
                dir_ = "看多" if val > 0 else "看空"
            else:
                dir_ = bias
            # 强度：±200 表示可能反转（更强），±100 是普通
            strength = "强" if abs(val) == 200 else "中"

            # 位置验证：看多形态在低位才可靠，看空在高位才可靠
            # 用当日收盘价算当时的位置
            p_hi = float(d["high"].iloc[:i + 1].tail(250).max())
            p_lo = float(d["low"].iloc[:i + 1].tail(250).min())
            p_pos = (float(c[i]) - p_lo) / (p_hi - p_lo) * 100 if p_hi > p_lo else 50

            pos_ok = None
            pos_note = f"当时的区间位置 {p_pos:.0f}%"
            if dir_ == "看多":
                pos_ok = p_pos < 55
                pos_note += "，低位反转更可信" if pos_ok else "，高位出现的看多形态容易失败"
            else:
                pos_ok = p_pos > 45
                pos_note += "，高位见顶更可靠" if pos_ok else "，低位出现的看空形态容易是假摔"

            # 量能验证
            v_base = float(np.mean(v[max(0, i - 20):i])) if i > 20 else float(np.mean(v[:i + 1]))
            v_ratio = float(v[i]) / v_base if v_base > 0 else 1
            vol_ok = v_ratio >= 1.1
            vol_note = f"当日量能是前20日均量的 {v_ratio:.2f} 倍" + (
                "，有量配合" if vol_ok else "，缩量形态可信度打折")

            score = 0
            score += 2 if strength == "强" else 1
            score += 1 if pos_ok else -1
            score += 1 if vol_ok else 0

            signals.append({
                "date": dates[i],
                "days_ago": n - 1 - i,
                "name": cn,
                "direction": dir_,
                "strength": strength,
                "value": int(val),
                "position_pct": round(p_pos, 1),
                "position_ok": bool(pos_ok),
                "position_note": pos_note,
                "volume_ratio": round(v_ratio, 2),
                "volume_ok": bool(vol_ok),
                "volume_note": vol_note,
                "score": score,
                "verdict": ("可信" if score >= 3 else "存疑" if score >= 1 else "大概率无效"),
            })

    # 按"离现在最近 + 分数高"排序
    signals.sort(key=lambda x: (x["days_ago"], -x["score"]))
    top = signals[:6]

    note = (f"扫描 {len(MEANINGFUL)} 种低频形态，命中 {len(signals)} 个信号，"
            f"过滤掉 {len(filtered)} 种高频噪音形态")
    if not signals:
        note = "最近 %d 个交易日没有出现值得关注的 K 线形态" % recent_days

    return {
        "signals": top,
        "freq_filtered": filtered,
        "has_talib": True,
        "note": note,
        "excluded_noisy": list(NOISY.values()),
    }


def candlestick_summary(cs):
    """把形态信号汇总成一句判断，供总结页使用"""
    if not cs.get("signals"):
        return {"bias": "中性", "text": cs.get("note", "无信号"), "valid_count": 0}

    bull = [s for s in cs["signals"] if s["direction"] == "看多" and s["score"] >= 2]
    bear = [s for s in cs["signals"] if s["direction"] == "看空" and s["score"] >= 2]

    if len(bull) > len(bear):
        bias = "偏多"
        names = "、".join(s["name"] for s in bull[:3])
        text = f"最近出现可参考的看多形态：{names}"
    elif len(bear) > len(bull):
        bias = "偏空"
        names = "、".join(s["name"] for s in bear[:3])
        text = f"最近出现可参考的看空形态：{names}"
    else:
        bias = "中性"
        text = "多空形态信号互相抵消"

    return {"bias": bias, "text": text, "valid_count": len(bull) + len(bear)}
