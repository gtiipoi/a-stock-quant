# -*- coding: utf-8 -*-
"""
summary.py —— 股票总结
================================================================
把分散在 8 个页签里的信息汇总成一份可直接阅读/转发的报告：

    一句话结论 → 五档评级 → 六维打分 → 关键价位 → 风险点 → 完整 Markdown

评级算法是**加权加减分**，每一项都写清依据，不玩黑盒。
最重要的权重给了「同形态历史胜率」—— 那是唯一用真实历史检验过的证据。
"""

import time
import numpy as np


def _f(v, nd=2):
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return round(float(v), nd)
    except Exception:
        return None


def build_summary(code, name, df, quant, pattern_mod, fd, market_df=None, stats=None):
    """组装总结。各数据源单独 try，缺了哪块就标"不可用"，不整体失败。"""
    last = float(df["close"].iloc[-1])
    prev = float(df["close"].iloc[-2]) if len(df) > 1 else last
    pct = (last / prev - 1) * 100
    data_date = str(df["date"].iloc[-1])[:10]

    score = 0.0
    dims = []      # [{name, score, verdict, detail}]
    risks = []
    warnings = []

    def add_dim(name, sc, verdict, detail):
        nonlocal score
        score += sc
        dims.append({"name": name, "score": round(sc, 1), "verdict": verdict, "detail": detail})

    # ---------- ① 技术面 ----------
    tech = {}
    try:
        d2 = quant.compute_indicators(df.copy())
        sc, action, reason = quant.gen_signal(d2)
        last_row = d2.iloc[-1]
        tech = {
            "score": int(sc), "action": action, "reason": reason,
            "j": _f(last_row.get("j")),
            "atr_pct": _f(last_row.get("atr") / last * 100) if last else None,
            "rsi": _f(last_row.get("rsi")),
            "vol_ratio": _f(last_row.get("vol_ratio")),
            "ma5": _f(last_row.get("ma5")),
            "ma20": _f(last_row.get("ma20")),
            "ma60": _f(last_row.get("ma60")),
        }
        add_dim("技术面", sc * 0.5, action, "、".join(reason) or "无明确信号")
    except Exception as e:
        add_dim("技术面", 0, "不可用", str(e)[:60])

    # ---------- ② 形态 ----------
    pats = []
    try:
        pr = pattern_mod.scan_patterns(df, market_df=market_df, fund=None)
        pats = pr.get("patterns", [])
        if pats:
            p = pats[0]
            if p.get("realized"):
                add_dim("形态", -1, "已兑现(利好出尽)",
                        f"{p['name']}（{p['confidence']}%）目标 {p['target']} 已越过，驱动的行情已经走完")
            elif p["confidence"] >= 70:
                add_dim("形态", 2 if p["bias"] == "看多" else -2, p["bias"],
                        f"{p['name']}（{p['confidence']}%）{p['status']}，颈线 {p['neckline']}")
            elif p["confidence"] >= 50:
                add_dim("形态", 1 if p["bias"] == "看多" else -1, p["bias"] + "(弱)",
                        f"{p['name']}（{p['confidence']}%）{p['status']}")
            else:
                add_dim("形态", 0, "存疑", f"{p['name']}（{p['confidence']}%）可信度不足")
        else:
            add_dim("形态", 0, "无形态", pr.get("note", "")[:60])
    except Exception as e:
        add_dim("形态", 0, "不可用", str(e)[:60])

    # ---------- ③ 同形态历史胜率（权重最高） ----------
    edge = None
    if stats and stats.get("win_rate") is not None and stats.get("baseline") is not None:
        edge = stats["win_rate"] - stats["baseline"]
        if edge >= 5:
            add_dim("历史胜率", 2.5, "明显占优",
                    f"同形态 {stats['samples']} 次，5日上涨概率 {stats['win_rate']}% vs 基准 {stats['baseline']}%")
        elif edge >= 1:
            add_dim("历史胜率", 1, "略占优",
                    f"5日上涨概率 {stats['win_rate']}% vs 基准 {stats['baseline']}%")
        elif edge > -1:
            add_dim("历史胜率", 0, "与基准持平",
                    f"5日上涨概率 {stats['win_rate']}% vs 基准 {stats['baseline']}%")
        elif edge > -5:
            add_dim("历史胜率", -1, "略差于基准",
                    f"5日上涨概率 {stats['win_rate']}% vs 基准 {stats['baseline']}%")
        else:
            add_dim("历史胜率", -2.5, "明显差于基准",
                    f"5日上涨概率 {stats['win_rate']}% vs 基准 {stats['baseline']}%（低 {abs(edge):.1f}pp）")
    else:
        add_dim("历史胜率", 0, "不可用", "同形态统计缺失")

    # ---------- ④ 资金 ----------
    fund_info = None
    try:
        fund_info = fd.main_fund(code)
        if fund_info.get("available"):
            n5 = fund_info.get("net_5d") or 0
            if n5 > 1:
                add_dim("主力资金", 2, "净流入", f"近5日 {n5:+.2f} 亿；{fund_info.get('state','')}")
            elif n5 > 0:
                add_dim("主力资金", 0.8, "小幅流入", f"近5日 {n5:+.2f} 亿")
            elif n5 > -1:
                add_dim("主力资金", -0.8, "小幅流出", f"近5日 {n5:+.2f} 亿")
            else:
                add_dim("主力资金", -2, "净流出", f"近5日 {n5:+.2f} 亿；{fund_info.get('state','')}")
                risks.append(f"主力资金近5日净流出 {abs(n5):.2f} 亿")
        else:
            add_dim("主力资金", 0, "不可用", fund_info.get("error", "")[:50])
            warnings.append("主力资金接口不可用，资金这一路是盲的")
    except Exception as e:
        add_dim("主力资金", 0, "不可用", str(e)[:50])
        warnings.append("主力资金获取失败")

    # ---------- ⑤ 位置 ----------
    try:
        hi = float(df["high"].tail(250).max())
        lo = float(df["low"].tail(250).min())
        pos = (last - lo) / (hi - lo) * 100 if hi > lo else 50
        ma60 = tech.get("ma60") if tech else None
        above_ma60 = (ma60 is not None and last > float(ma60))
        if pos > 85:
            add_dim("位置", -1.5, "高位", f"近一年区间 {pos:.0f}% 位置（{lo:.2f}~{hi:.2f}）")
            risks.append(f"处在近一年 {pos:.0f}% 高位，回撤空间大")
        elif pos > 60:
            add_dim("位置", -0.5, "中高位", f"近一年区间 {pos:.0f}% 位置")
        elif pos > 30:
            add_dim("位置", 0, "中部", f"近一年区间 {pos:.0f}% 位置")
        else:
            # 低位要看趋势：站上 MA60 才算"低位有支撑"，否则是阴跌，不给分
            if above_ma60:
                add_dim("位置", 1, "低位(站上MA60)", f"近一年区间 {pos:.0f}% 位置（{lo:.2f}~{hi:.2f}）")
            else:
                add_dim("位置", 0, "低位(仍在下行)", f"近一年区间 {pos:.0f}% 位置，但跌破 MA60，是阴跌不是机会")
    except Exception:
        pos = 50
        add_dim("位置", 0, "不可用", "")

    # ---------- ⑥ 超买超卖（之前完全没算，是漏判主因） ----------
    try:
        j = float(tech.get("j") or 50)
        rsi = float(tech.get("rsi") or 50)
        if j > 90 or rsi > 75:
            add_dim("超买超卖", -1.2, "超买",
                    f"KDJ 的 J 值 {j:.1f}" + (f"、RSI {rsi:.1f}" if rsi > 75 else "") + "，短期回调压力大")
            risks.append(f"KDJ 的 J 值 {j:.1f}（>90 为超买区），短期有回调压力")
        elif j < 10 or rsi < 30:
            add_dim("超买超卖", 1, "超卖", f"J 值 {j:.1f}、RSI {rsi:.1f}，短期有反弹需求")
        else:
            add_dim("超买超卖", 0, "中性", f"J 值 {j:.1f}、RSI {rsi:.1f}")
    except Exception:
        add_dim("超买超卖", 0, "不可用", "")

    # ---------- ⑦ 波动 ----------
    try:
        atr_pct = float(tech.get("atr_pct") or 0) if tech else 0.0
        if atr_pct > 7:
            add_dim("波动", -1, "极高", f"ATR {atr_pct}%，日均波动过大，止损容易被噪音打掉")
            risks.append(f"日均波动 {atr_pct}%，属于高波动股，仓位必须压低")
        elif atr_pct > 4:
            add_dim("波动", -0.3, "偏高", f"ATR {atr_pct}%")
        else:
            add_dim("波动", 0.3, "正常", f"ATR {atr_pct}%")
    except Exception:
        add_dim("波动", 0, "不可用", "")

    # ---------- 评级 ----------
    if score >= 3.5:
        level, rating = "buy", "看多"
    elif score >= 1.2:
        level, rating = "watch", "偏多"
    elif score > -1.2:
        level, rating = "hold", "中性"
    elif score > -3.5:
        level, rating = "avoid", "偏空"
    else:
        level, rating = "avoid", "看空"

    # ---------- 一句话结论 ----------
    best = max(dims, key=lambda d: abs(d["score"])) if dims else None
    head_parts = []
    head_parts.append(f"{rating}（综合 {score:+.1f} 分）")
    if edge is not None and edge <= -5:
        head_parts.append(f"同形态历史胜率仅 {stats['win_rate']}%（低于基准 {abs(edge):.1f}pp）")
    if pats and pats[0].get("realized"):
        head_parts.append(f"{pats[0]['name']}已兑现")
    j = tech.get("j")
    if j is not None and float(j) > 90:
        head_parts.append(f"KDJ 的 J 值 {j}（超买）")
    headline = "，".join(head_parts)

    # ---------- 关键价位 ----------
    levels = {"pressure": [], "support": []}
    try:
        lv = quant.key_levels(df)
        levels["support"] = lv.get("support", [])[:4]
        levels["pressure"] = lv.get("resistance", [])[:4]
    except Exception:
        pass
    try:
        from drawlines import smart_lines
        dl = smart_lines(df, lookback=200)
        if dl.get("fib"):
            levels["fib"] = dl["fib"]
    except Exception:
        pass

    # ---------- 基本面 ----------
    basic = {}
    try:
        prof = fd.company_profile(code)
        basic = {
            "full_name": prof.get("full_name"),
            "industry": prof.get("industry"),
            "float_cap": prof.get("float_cap_yi"),
            "main_business": (prof.get("main_business") or "")[:80],
            "listed": prof.get("listed"),
        }
    except Exception:
        pass

    # ---------- Markdown ----------
    md = render_markdown(code, name, data_date, last, pct, headline, rating, level,
                         score, dims, levels, risks, warnings, basic, pats, fund_info, stats)

    return {
        "ok": True,
        "code": code,
        "name": name,
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "data_date": data_date,
        "price": _f(last),
        "pct": _f(pct),
        "headline": headline,
        "rating": rating,
        "level": level,
        "score": round(score, 1),
        "dims": dims,
        "levels": levels,
        "risks": risks,
        "warnings": warnings,
        "basic": basic,
        "patterns": [{"name": p["name"], "confidence": p["confidence"], "bias": p["bias"],
                      "status": p["status"], "realized": p.get("realized"),
                      "neckline": p.get("neckline"), "target": p.get("target")} for p in pats[:3]],
        "markdown": md,
    }


def render_markdown(code, name, data_date, last, pct, headline, rating, level,
                    score, dims, levels, risks, warnings, basic, pats, fund_info, stats):
    L = []
    L.append(f"# {name}（{code}）股票总结")
    L.append("")
    L.append(f"> 数据日期：{data_date}　|　生成：{time.strftime('%Y-%m-%d %H:%M')}")
    L.append("")
    L.append(f"## 结论：{rating}（{score:+.1f} 分）")
    L.append("")
    L.append(f"**{headline}**")
    L.append("")
    L.append(f"现价 **{last:.2f}**（{pct:+.2f}%）")
    L.append("")

    sec = [0]

    def head(title):
        sec[0] += 1
        L.append(f"## {sec[0]}、{title}")
        L.append("")

    if basic:
        head("公司")
        if basic.get("full_name"):
            L.append(f"- 全称：{basic['full_name']}")
        if basic.get("industry"):
            L.append(f"- 行业：{basic['industry']}")
        if basic.get("float_cap"):
            L.append(f"- 流通市值：{basic['float_cap']} 亿")
        if basic.get("listed"):
            L.append(f"- 上市：{basic['listed']}")
        if basic.get("main_business"):
            L.append(f"- 主营：{basic['main_business']}")
        L.append("")

    head("六维打分")
    L.append("")
    L.append("| 维度 | 得分 | 判定 | 依据 |")
    L.append("|---|---|---|---|")
    for d in dims:
        L.append(f"| {d['name']} | {d['score']:+.1f} | {d['verdict']} | {d['detail']} |")
    L.append("")

    if pats:
        head("形态")
        L.append("")
        for p in pats:
            mark = "（已兑现）" if p.get("realized") else ""
            L.append(f"- **{p['name']}** {p['confidence']}% {p['bias']} {p['status']}{mark}")
            L.append(f"  颈线 {p.get('neckline')}　目标 {p.get('target')}")
        L.append("")

    if fund_info and fund_info.get("available"):
        head("主力资金")
        L.append("")
        L.append(f"- 今日 {fund_info.get('net_1d')} 亿　5日 {fund_info.get('net_5d')} 亿　20日 {fund_info.get('net_20d')} 亿")
        L.append(f"- 状态：{fund_info.get('state', '')}")
        L.append("")

    head("关键价位")
    L.append("")
    if levels.get("pressure"):
        L.append("**压力**：" + "　".join(f"{x['name']} {x['price']}" for x in levels["pressure"]))
    if levels.get("support"):
        L.append("")
        L.append("**支撑**：" + "　".join(f"{x['name']} {x['price']}" for x in levels["support"]))
    if levels.get("fib"):
        L.append("")
        L.append("**斐波那契**：" + "　".join(f"{x['label']} {x['price']}" for x in levels["fib"]))
    L.append("")

    if risks:
        head("风险点")
        L.append("")
        for r in risks:
            L.append(f"- {r}")
        L.append("")

    if warnings:
        head("数据缺口")
        L.append("")
        for w in warnings:
            L.append(f"- {w}")
        L.append("")

    L.append("---")
    L.append("")
    L.append("⚠️ 本总结由本地量化工具生成，基于历史数据统计，不构成投资建议。买卖盈亏自负。")
    return "\n".join(L)
