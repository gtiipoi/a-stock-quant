# -*- coding: utf-8 -*-
"""
debate.py —— 多空辩论（借鉴 TradingAgents-CN 的架构，但不用 LLM）
================================================================
TradingAgents-CN 的做法：
    分析层各自出报告（技术/情绪/新闻/基本面）
    → 看多研究员 vs 看空研究员多轮辩论
    → 激进/保守/中立三方风控辩论
    → 交易员裁决

我们改成纯规则版（不需要 LLM，可复现、可复核）：
    ① 证据收集   每个维度产出「支持买入」和「反对买入」的条目，各自带权重
    ② 双方陈述   汇总成看多清单 / 看空清单，按权重排序
    ③ 分歧识别   找多空双方最强证据的对立点（这是决策的关键）
    ④ 裁决       加权比较，输出倾向 + 信心度

为什么不直接用分数相加：
    分数相加会掩盖矛盾。比如「技术面 +2.4、历史胜率 -2.5」相加等于 -0.1 看着中性，
    但真相是「技术面漂亮但统计上不占优」—— 这个信息必须显式说出来。
"""

import numpy as np


def _add(bucket, source, point, weight, detail="", verifiable=True):
    bucket.append({
        "source": source, "point": point, "weight": round(float(weight), 2),
        "detail": detail, "verifiable": verifiable,
    })


def collect(summary=None, pattern=None, candlestick=None, cyq=None,
            news=None, sentiment=None, plan=None) -> dict:
    """从各维度收集证据 → (bull_list, bear_list)"""
    bull, bear = [], []

    # ── ① 六维打分（summary.dims）──
    if summary and summary.get("dims"):
        for d in summary["dims"]:
            sc = float(d.get("score") or 0)
            if abs(sc) < 0.5:
                continue
            name = d.get("name")
            # 形态维度由 pattern 单独处理，避免同一个证据算两遍
            if name == "形态":
                continue
            detail = d.get("detail", "")
            if sc > 0:
                _add(bull, name, f"{name}：{d.get('verdict','')}", sc, detail)
            else:
                _add(bear, name, f"{name}：{d.get('verdict','')}", abs(sc), detail)

    # ── ② 形态 ──
    if pattern and pattern.get("patterns"):
        p = pattern["patterns"][0]
        conf = float(p.get("confidence") or 0) / 25.0   # 折算成 0~4 权重
        if p.get("realized"):
            _add(bear, "形态", f"{p['name']}已兑现（目标 {p.get('target')} 已越过）",
                 conf * 0.6, "形态驱动的行情已经走完，不能当入场依据")
        elif p.get("bias") == "看多" and conf >= 2:
            _add(bull, "形态", f"{p['name']}（{p['confidence']}%）{p['status']}",
                 conf, f"颈线 {p.get('neckline')} 目标 {p.get('target')}")
        elif p.get("bias") == "看空" and conf >= 2:
            _add(bear, "形态", f"{p['name']}（{p['confidence']}%）{p['status']}",
                 conf, f"颈线 {p.get('neckline')} 目标 {p.get('target')}")

    # ── ③ K 线形态 ──
    if candlestick and candlestick.get("signals"):
        for s in candlestick["signals"][:3]:
            if s.get("score", 0) < 2:      # 只收可信度够的
                continue
            w = 0.8 if s.get("verdict") == "可信" else 0.4
            tgt = bull if s["direction"] == "看多" else bear
            _add(tgt, "K线形态", f"{s['date']} {s['name']}（{s['verdict']}）", w,
                 s.get("position_note", ""))

    # ── ④ 筹码 ──
    if cyq and cyq.get("ok"):
        pr = float(cyq.get("profit_ratio") or 50)
        if pr > 80:
            _add(bear, "筹码", f"获利盘 {pr}%，上方抛压小但获利了结风险高", 0.8,
                 f"平均成本 {cyq.get('avg_cost')}，现价 {cyq.get('current')}")
        elif pr < 20:
            _add(bear, "筹码", f"获利盘仅 {pr}%，{cyq.get('trapped_ratio')}% 被套",
                 1.2, f"上方每涨一点都有解套盘；90% 成本区间 {cyq.get('band90')}")
        near = cyq.get("near_peak")
        if near and near.get("distance_pct", 0) > 0 and abs(near["distance_pct"]) < 5:
            _add(bear, "筹码", f"上方 {near['distance_pct']}% 有筹码峰（{near['price']}）",
                 1.0, "涨到那一带会遇到密集抛压")

    # ── ⑤ 消息面 ──
    if news and news.get("ok"):
        if news.get("bear_count", 0) > news.get("bull_count", 0):
            _add(bear, "消息面", f"利空 {news['bear_count']} 条 vs 利好 {news['bull_count']} 条",
                 1.8, "；".join(news.get("bear", [])[:2]))
        elif news.get("bull_count", 0) > news.get("bear_count", 0):
            _add(bull, "消息面", f"利好 {news['bull_count']} 条 vs 利空 {news['bear_count']} 条",
                 1.8, "；".join(news.get("bull", [])[:2]))

    # ── ⑥ 人气 ──
    if sentiment and sentiment.get("ok"):
        heat = sentiment.get("heat")
        rank = sentiment.get("rank_now")
        if heat in ("极热", "很热"):
            _add(bear, "人气", f"人气排名 {rank}（{heat}），散户扎堆", 1.0,
                 "人气是反向指标，情绪高点常是价格高点")
        elif heat in ("极冷",):
            _add(bull, "人气", f"人气排名 {rank}（{heat}），无人问津", 0.8,
                 "冷门股可能是底部区域，但要等催化")
        c5 = sentiment.get("change_5d")
        if c5 is not None and c5 > 500:
            _add(bear, "人气", f"5 日内排名下滑 {c5} 位，人气退潮", 0.6,
                 f"5 日前 {sentiment.get('rank_5d')} → 现在 {rank}")

    # ── ⑦ 交易计划 ──
    if plan and plan.get("ok"):
        rr = float(plan.get("rr") or 0)
        if rr >= 2:
            _add(bull, "风险回报", f"风险回报比 {rr}:1，止损空间小", 1.2,
                 f"止损 {plan.get('stop',{}).get('price')}、目标 {plan.get('primary_target',{}).get('price')}")
        elif rr < 1.2:
            _add(bear, "风险回报", f"风险回报比仅 {rr}:1，不划算", 1.0,
                 "赚的空间和亏的空间差不多，不值得下手")

    bull.sort(key=lambda x: -x["weight"])
    bear.sort(key=lambda x: -x["weight"])
    return {"bull": bull, "bear": bear}


def debate(evidence: dict, code: str = "", name: str = "") -> dict:
    """裁决：加权比较 + 分歧识别"""
    bull, bear = evidence["bull"], evidence["bear"]
    bs = round(sum(x["weight"] for x in bull), 2)
    rs = round(sum(x["weight"] for x in bear), 2)
    net = round(bs - rs, 2)

    # 裁决
    if net >= 2.5:
        verdict, level, conf = "看多", "buy", min(95, 50 + net * 8)
    elif net >= 1:
        verdict, level, conf = "偏多", "watch", min(85, 45 + net * 8)
    elif net > -1:
        verdict, level, conf = "僵持", "hold", 40
    elif net > -2.5:
        verdict, level, conf = "偏空", "avoid", min(85, 45 + abs(net) * 8)
    else:
        verdict, level, conf = "看空", "avoid", min(95, 50 + abs(net) * 8)

    # 分歧点：双方最强证据
    top_bull = bull[0] if bull else None
    top_bear = bear[0] if bear else None
    disagreement = ""
    if top_bull and top_bear:
        disagreement = (f"最大分歧：看多方认为「{top_bull['point']}」（权重 {top_bull['weight']}），"
                        f"看空方认为「{top_bear['point']}」（权重 {top_bear['weight']}）。"
                        f"{'看空方的证据更硬' if top_bear['weight'] > top_bull['weight'] else '看多方的证据更硬' if top_bull['weight'] > top_bear['weight'] else '两边分量相当'}")
    elif top_bull:
        disagreement = f"只有看多证据：「{top_bull['point']}」"
    elif top_bear:
        disagreement = f"只有看空证据：「{top_bear['point']}」"

    # 一句话
    if verdict in ("看空", "偏空"):
        summary_text = (f"{verdict}（净空 {abs(net)} 分）。"
                        f"看空 {len(bear)} 条证据重 {rs}，看多 {len(bull)} 条只有 {bs}。")
    elif verdict in ("看多", "偏多"):
        summary_text = (f"{verdict}（净多 {net} 分）。"
                        f"看多 {len(bull)} 条证据重 {bs}，看空 {len(bear)} 条 {rs}。")
    else:
        summary_text = f"多空僵持（净 {net} 分），看多 {bs} vs 看空 {rs} —— 这种时候最该做的是等，不是猜。"

    return {
        "ok": True, "code": code, "name": name,
        "bull": bull, "bear": bear,
        "bull_score": bs, "bear_score": rs, "net": net,
        "verdict": verdict, "level": level, "confidence": round(conf),
        "summary": summary_text,
        "disagreement": disagreement,
        "note": ("规则化辩论：每个维度产出带权重的证据，加权比较。"
                 "不是 LLM 生成，每条都可复核来源。"),
    }


def run_all(code: str, summary=None, pattern=None, candlestick=None,
            cyq=None, news_digest=None, sentiment=None, plan=None) -> dict:
    ev = collect(summary=summary, pattern=pattern, candlestick=candlestick,
                 cyq=cyq, news=news_digest, sentiment=sentiment, plan=plan)
    name = ""
    if summary:
        name = summary.get("name") or ""
    return debate(ev, code=code, name=name)
