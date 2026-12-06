# -*- coding: utf-8 -*-
"""
timeline.py —— 复盘时间轴
================================================================
把每笔交易放回它发生时的市场环境里看：

    买入那天股价多少、当时评级什么、之后涨到哪、跌到哪、现在多少

不是事后诸葛亮，是让你看清「当时你面对的是什么」。
"""

import time
from concurrent.futures import ThreadPoolExecutor

_CACHE = {"ts": 0, "data": None}


def build(force: bool = False) -> dict:
    if not force and _CACHE["data"] and time.time() - _CACHE["ts"] < 600:
        d = dict(_CACHE["data"])
        d["cached"] = True
        return d

    import portfolio_extra as PE

    try:
        entries = (PE.journal_list() or {}).get('items') or []
    except Exception:
        entries = []

    if not entries:
        return {
            "ok": True, "count": 0, "items": [],
            "note": "交易日志还是空的。去「交易日志」记几笔（买入/卖出），这里会自动生成时间轴。",
        }

    # 按日期排序
    entries = sorted(entries, key=lambda x: str(x.get("date") or ""))

    # 需要每只票的行情（算买卖点当时的价、之后的最高/最低）
    codes = list({e.get("code") for e in entries if e.get("code")})

    def _load(code):
        try:
            import quant as Q
            df = Q.ensure_columns(Q.load_data(code, adjust=""))   # 不复权：和实际成交价比
            return code, df
        except Exception:
            return code, None

    data = {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        for code, df in ex.map(_load, codes):
            data[code] = df

    items = []
    for e in entries:
        code = e.get("code")
        df = data.get(code)
        date = str(e.get("date") or "")[:10]
        price = e.get("price")
        shares = e.get("shares")
        action = str(e.get("action") or "")

        row = {
            "date": date,
            "code": code,
            "action": action,
            "price": price,
            "shares": shares,
            "reason": e.get("reason") or "",
            "mood": e.get("mood") or "",
            "expect": e.get("expect"),
            "expect_days": e.get("expect_days"),
            "note": "",
            "after": None,
        }

        # 用行情补：当时的评级、之后最高/最低、现在多少
        if df is not None and len(df):
            try:
                df2 = df.copy()
                df2["date"] = df2["date"].astype(str).str.slice(0, 10)

                # 这笔交易那天的数据（如果非交易日，取最近的）
                same = df2[df2["date"] == date]
                if not len(same):
                    # 优先往前找（交易日当天或之前）
                    before = df2[df2["date"] <= date].tail(1)
                    if len(before):
                        same = before
                        row["note"] = "记录日非交易日，取前一个交易日"
                    else:
                        after2 = df2[df2["date"] > date].head(1)
                        if len(after2):
                            same = after2
                            row["note"] = "记录日早于行情起点，取最早的交易日"
                if len(same):
                    cur = same.iloc[0]
                    row["day_date"] = str(cur["date"])[:10]
                    row["day_open"] = round(float(cur["open"]), 2)
                    row["day_close"] = round(float(cur["close"]), 2)
                    row["day_high"] = round(float(cur["high"]), 2)
                    row["day_low"] = round(float(cur["low"]), 2)
                else:
                    row["note"] = "这天没有行情数据"

                # 之后 20 天
                after = df2[df2["date"] > date].head(20)
                if len(after):
                    row["after"] = {
                        "high": round(float(after["high"].max()), 2),
                        "low": round(float(after["low"].min()), 2),
                        "last": round(float(after["close"].iloc[-1]), 2),
                        "days": len(after),
                    }
                    if price:
                        row["after"]["max_gain"] = round(
                            (row["after"]["high"] / float(price) - 1) * 100, 1)
                        row["after"]["max_loss"] = round(
                            (row["after"]["low"] / float(price) - 1) * 100, 1)

                # 价格合理性检查：成交价和当日行情差太多说明日期记错了
                if price and row.get("day_high"):
                    dh = row["day_high"]
                    dl = row.get("day_low") or dh
                    if price > dh * 1.15:
                        extra = f"记录价 {price} 比当日最高 {dh} 高 {(price/dh-1)*100:.0f}%，买入日期可能记错"
                        row["note"] = (row.get("note") or "") + ("；" if row.get("note") else "") + extra
                    elif price < dl * 0.85:
                        extra = f"记录价 {price} 比当日最低 {dl} 低 {(1-price/dl)*100:.0f}%，买入日期可能记错"
                        row["note"] = (row.get("note") or "") + ("；" if row.get("note") else "") + extra

                # 现价
                row["now"] = round(float(df2["close"].iloc[-1]), 2)
                if price:
                    row["now_vs_trade"] = round((row["now"] / float(price) - 1) * 100, 1)

                # 当时的评级
                try:
                    import quant as Q
                    sub = Q.compute_indicators(df2[df2["date"] <= date].copy())
                    if len(sub):
                        _s, rating, _sig = Q.gen_signal(sub)
                        row["rating_then"] = rating
                except Exception:
                    pass
            except Exception as ex:
                row["note"] = f"补数据失败：{type(ex).__name__}"

        items.append(row)

    # 统计
    buys = [x for x in items if "买" in x["action"]]
    sells = [x for x in items if "卖" in x["action"]]

    # 事后看：买入后 20 天最高涨幅
    buy_gains = [x["after"]["max_gain"] for x in buys
                 if x.get("after") and x["after"].get("max_gain") is not None]
    buy_losses = [x["after"]["max_loss"] for x in buys
                  if x.get("after") and x["after"].get("max_loss") is not None]

    out = {
        "ok": True,
        "count": len(items),
        "buy": len(buys),
        "sell": len(sells),
        "items": items,
        "stat": {
            "avg_max_gain": round(sum(buy_gains) / len(buy_gains), 1) if buy_gains else None,
            "avg_max_loss": round(sum(buy_losses) / len(buy_losses), 1) if buy_losses else None,
            "best": max(buy_gains) if buy_gains else None,
            "worst": min(buy_losses) if buy_losses else None,
        },
        "cached": False,
    }
    _CACHE["ts"] = time.time()
    _CACHE["data"] = out
    return out
