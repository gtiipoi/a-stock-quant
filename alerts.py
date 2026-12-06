# -*- coding: utf-8 -*-
"""
alerts.py —— 关键价位提醒
================================================================
解决的问题：止损 23.93、减仓 28.50 这些价位都算出来了，但你不看页面就不知道破没破。

设计：
    每次检查都返回「当前处于哪个区间」，不做"只报变化"的复杂状态机
    （那种设计一旦漏跑一天就错乱）。定时推送里每天附一份，你也可以随时手动查。

五个档位（从危险到有利）：
    🔴 跌破止损   —— 该走
    🟠 接近止损   —— 距止损 3% 内
    🟡 到减仓位   —— 该减仓
    🟢 突破压力   —— 可能加速
    ⚪ 正常区间
"""

import pandas as pd

import positions as pos_mod


def _num(v):
    try:
        f = float(v)
        return None if pd.isna(f) else f
    except Exception:
        return None


def check_one(code: str, cost: float, shares: int, df, levels: dict,
              rating: str = "") -> dict:
    """检查一只票的关键位

    df: 带 close 列的 DataFrame
    levels: key_levels 的返回，含 stop / reduce / pressure / support 等
    """
    if df is None or len(df) == 0:
        return {"ok": False, "error": "没有行情数据"}

    price = _num(df["close"].iloc[-1])
    if price is None:
        return {"ok": False, "error": "最新价缺失"}

    stop = _num(levels.get("stop"))
    reduce_px = _num(levels.get("reduce"))
    support = _num(levels.get("support"))
    pressure = _num(levels.get("pressure"))

    pnl_pct = round((price / cost - 1) * 100, 2) if cost else None
    pnl = round((price - cost) * shares, 0) if cost and shares else None

    alert = {"level": "normal", "icon": "⚪", "title": "", "text": "", "action": ""}

    if stop and price <= stop:
        alert = {
            "level": "critical", "icon": "🔴",
            "title": "跌破止损",
            "text": f"现价 {price} 已跌破止损位 {round(stop,2)}（低 {round(abs(price/stop-1)*100,1)}%）",
            "action": "按纪律该走了。如果还想拿，至少先减一半",
        }
    elif stop and price <= stop * 1.035:
        alert = {
            "level": "danger", "icon": "🟠",
            "title": "接近止损",
            "text": f"现价 {price}，距止损 {round(stop,2)} 只剩 {round(abs(price/stop-1)*100,1)}%",
            "action": "盯着点，破位就走，别临时改止损价",
        }
    elif reduce_px and price >= reduce_px:
        alert = {
            "level": "warning", "icon": "🟡",
            "title": "到减仓位",
            "text": f"现价 {price} 已到减仓位 {round(reduce_px,2)}",
            "action": "减一部分。这是计划里的价位，别因为涨了就不舍得",
        }
    elif pressure and price >= pressure:
        alert = {
            "level": "good", "icon": "🟢",
            "title": "突破压力",
            "text": f"现价 {price} 突破压力位 {round(pressure,2)}",
            "action": "突破放量可以看高一线；缩量突破多半是假的",
        }

    if alert["level"] == "normal":
        bits = []
        if stop:
            bits.append(f"距止损 {round((price/stop-1)*100,1)}%")
        if pressure:
            bits.append(f"距压力 {round((pressure/price-1)*100,1)}%")
        alert["text"] = f"现价 {price}　" + "　".join(bits)
        alert["action"] = ""

    return {
        "ok": True, "code": code, "price": price, "cost": cost,
        "shares": shares, "pnl": pnl, "pnl_pct": pnl_pct,
        "stop": stop, "reduce": reduce_px,
        "support": support, "pressure": pressure,
        "rating": rating,
        **alert,
    }


def check_all(provider) -> dict:
    """检查所有持仓

    provider(code) -> (df, levels, rating)  由调用方提供（复用 webapp 里的取数与计算）
    """
    items = pos_mod.load_items()
    results, counts = [], {"critical": 0, "danger": 0, "warning": 0,
                           "good": 0, "normal": 0}

    for it in items:
        code = str(it.get("code") or "").zfill(6)
        cost = _num(it.get("cost")) or 0
        shares = int(it.get("shares") or 0)
        try:
            df, levels, rating = provider(code)
        except Exception as e:
            results.append({"ok": False, "code": code, "error": str(e)[:100]})
            continue
        r = check_one(code, cost, shares, df, levels, rating)
        if r.get("ok"):
            r["name"] = it.get("name") or ""
            results.append(r)
            counts[r["level"]] = counts.get(r["level"], 0) + 1
        else:
            results.append({"ok": False, "code": code, "error": r.get("error")})

    # 排序：危险在前
    order = {"critical": 0, "danger": 1, "warning": 2, "good": 3, "normal": 4}
    results.sort(key=lambda x: order.get(x.get("level"), 9))

    urgent = [r for r in results if r.get("level") in ("critical", "danger", "warning")]

    return {
        "ok": True,
        "count": len(results),
        "counts": counts,
        "urgent": urgent,
        "items": results,
        "summary": (f"{counts['critical']} 只破位、{counts['danger']} 只接近止损、"
                    f"{counts['warning']} 只到减仓位" if urgent
                    else "所有持仓都在正常区间"),
    }


def to_markdown(alerts: dict) -> str:
    """转成推送用的 markdown 片段"""
    if not alerts.get("ok") or not alerts.get("urgent"):
        return ""
    L = ["### ⚠ 关键位提醒", ""]
    for a in alerts["urgent"]:
        L.append(f"{a['icon']} **{a.get('name','')}** {a['code']}　{a['title']}")
        L.append(f"　　{a['text']}")
        if a.get("action"):
            L.append(f"　　→ {a['action']}")
    return "\n".join(L)
