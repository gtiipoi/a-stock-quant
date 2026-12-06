# -*- coding: utf-8 -*-
"""
life.py —— 我的人生 K 线
================================================================
不是交易数据，是你自己写的人生。

每个事件 = 一根 K 线
    涨跌幅 决定柱子高度和颜色（正=绿，负=红）
    累计起来 = 人生指数曲线

存 life.json（已 gitignore）
"""

import json
import os
import time

PATH = "life.json"

# 第一次打开的示例（用户可改可删）
DEFAULT_EVENTS = [
    {
        "date": "2006-08-07",
        "title": "出生",
        "icon": "👶",
        "change": 100,
        "note": "农村老家，爸爸妈妈都在身边。简单、温暖、幸福——人生的起点。",
        "tag": "起点",
    },
    {
        "date": "2007-08-07",
        "title": "一岁",
        "icon": "🍼",
        "change": 15,
        "note": "每天醒来爸妈都在，有人陪着、有人照顾，不用想任何事情。",
        "tag": "底色",
    },
    {
        "date": "2010-01-01",
        "title": "童年",
        "icon": "🧸",
        "change": 5,
        "note": "1~6 岁没什么记忆，就是安安稳稳地长大。不是每段时光都要被记住。",
        "tag": "平淡",
    },
    {
        "date": "2013-09-01",
        "title": "上小学",
        "icon": "🎒",
        "change": 40,
        "note": "认识第一批朋友，成绩也挺好。开始知道自己不是学不好的人。",
        "tag": "顺风",
    },
    {
        "date": "2019-09-01",
        "title": "上初中",
        "icon": "📱",
        "change": -35,
        "note": "爱玩手机，成绩掉下来。第一次因为贪玩落后。",
        "tag": "第一次落后",
    },
    {
        "date": "2022-06-15",
        "title": "中考逆袭",
        "icon": "🔥",
        "change": 90,
        "note": "初三拼一把，把落下的追回来，考上一中。人生第一次逆袭。",
        "tag": "第一次逆袭",
    },
    {
        "date": "2022-09-01",
        "title": "上高中",
        "icon": "⚽",
        "change": 10,
        "note": "前两年都在踢足球。快乐，也让高中不只有学习。",
        "tag": "热爱",
    },
    {
        "date": "2024-09-01",
        "title": "高三开局",
        "icon": "📉",
        "change": -40,
        "note": "全班四十多名。心里很清楚：这样下去高考结果不会好。",
        "tag": "第二次落后",
    },
    {
        "date": "2025-06-07",
        "title": "高考逆袭",
        "icon": "🏆",
        "change": 150,
        "note": "从四十多名考到全班第二。从班级后面一路追到最前面。",
        "tag": "第二次逆袭",
    },
    {
        "date": "2025-09-01",
        "title": "上大学",
        "icon": "🎓",
        "change": 50,
        "note": "湖北武汉·中南民族大学·电子信息工程。开始为以后打基础。",
        "tag": "新阶段",
    },
    {
        "date": "2026-12-06",
        "title": "现在",
        "icon": "🚀",
        "change": 20,
        "note": "20 岁，还在读大学。两次逆袭给的不是录取通知书，是「我能追回来」的信心。",
        "tag": "进行中",
    },
]


def _load() -> dict:
    if not os.path.exists(PATH):
        d = {"events": DEFAULT_EVENTS, "created": time.strftime("%Y-%m-%d")}
        _save(d)
        return d
    try:
        return json.load(open(PATH, encoding="utf-8"))
    except Exception:
        return {"events": []}


def _save(d: dict):
    json.dump(d, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def list_events() -> dict:
    d = _load()
    evs = sorted(d.get("events", []), key=lambda x: x.get("date", ""))
    return {"ok": True, "events": evs, "count": len(evs)}


def add_event(date: str, title: str, change: float,
              icon: str = "", note: str = "") -> dict:
    d = _load()
    evs = d.get("events", [])
    if not title or not title.strip():
        return {"ok": False, "error": "标题不能为空"}
    evs.append({
        "date": (date or time.strftime("%Y-%m-%d"))[:10],
        "title": title.strip()[:30],
        "icon": (icon or "⭐")[:4],
        "change": round(float(change), 1),
        "note": (note or "").strip()[:100],
    })
    d["events"] = evs
    _save(d)
    return {"ok": True, "count": len(evs)}


def del_event(idx: int) -> dict:
    d = _load()
    evs = sorted(d.get("events", []), key=lambda x: x.get("date", ""))
    if 0 <= idx < len(evs):
        evs.pop(idx)
        d["events"] = evs
        _save(d)
        return {"ok": True, "count": len(evs)}
    return {"ok": False, "error": "索引越界"}


def update_event(idx: int, **fields) -> dict:
    d = _load()
    evs = sorted(d.get("events", []), key=lambda x: x.get("date", ""))
    if not (0 <= idx < len(evs)):
        return {"ok": False, "error": "索引越界"}
    for k in ("date", "title", "icon", "change", "note"):
        if k in fields and fields[k] is not None:
            evs[idx][k] = fields[k]
    d["events"] = evs
    _save(d)
    return {"ok": True}


def kline() -> dict:
    """算成 K 线数据"""
    d = _load()
    evs = sorted(d.get("events", []), key=lambda x: x.get("date", ""))
    if not evs:
        return {"ok": True, "bars": [], "index": 100, "count": 0}

    bars = []
    idx = 100.0          # 人生指数，起点 100
    peak = 100.0
    max_dd = 0.0

    for e in evs:
        chg = float(e.get("change") or 0)
        open_v = idx
        close_v = idx * (1 + chg / 100)
        # 高低：用 change 的绝对值加一点随机感（确定性，不用真随机）
        amp = abs(chg) / 100 * open_v
        high_v = max(open_v, close_v) + amp * 0.15
        low_v = min(open_v, close_v) - amp * 0.15

        bars.append({
            "date": e.get("date"),
            "title": e.get("title"),
            "icon": e.get("icon") or "⭐",
            "note": e.get("note") or "",
            "change": chg,
            # K 线四价（用于画图）
            "open": round(open_v, 2),
            "close": round(close_v, 2),
            "high": round(high_v, 2),
            "low": round(low_v, 2),
            # ECharts candlestick 格式 [开, 收, 低, 高]
            "ohlc": [round(open_v, 2), round(close_v, 2),
                     round(low_v, 2), round(high_v, 2)],
        })

        idx = close_v
        peak = max(peak, idx)
        dd = (idx / peak - 1) * 100
        max_dd = min(max_dd, dd)

    total = (idx / 100 - 1) * 100

    # 最好 / 最坏的一根
    best = max(bars, key=lambda x: x["change"])
    worst = min(bars, key=lambda x: x["change"])

    return {
        "ok": True,
        "bars": bars,
        "count": len(bars),
        "index": round(idx, 1),
        "total_return": round(total, 1),
        "max_drawdown": round(max_dd, 1),
        "best": best,
        "worst": worst,
        "first_date": bars[0]["date"],
        "last_date": bars[-1]["date"],
        "verdict": _verdict(total, max_dd, len(bars)),
    }


def _verdict(total, dd, n):
    if n < 3:
        return "才刚开始，多记几件事才有意思"
    if total > 200:
        return f"人生指数涨了 {total:.0f}%，活得很用力"
    if total > 50:
        return f"整体向上 {total:.0f}%，中间有波折但过来了"
    if total > 0:
        return f"勉强正收益 {total:.0f}%，稳"
    if total > -50:
        return f"整体 -{abs(total):.0f}%，还没回本，但没崩"
    return f"人生指数 -{abs(total):.0f}%，跌得挺狠，但还活着"
