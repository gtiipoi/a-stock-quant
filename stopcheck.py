# -*- coding: utf-8 -*-
"""
stopcheck.py —— 止损提醒
================================================================
检查所有持仓是否跌破止损位，跌破就通过 notify 推送到企业微信。

三个级别：
    🔴 已跌破   现价 ≤ 止损价 → 该走了
    🟠 快到了   距止损 < 3%   → 准备
    ⚪ 安全     距止损 ≥ 3%
"""

from concurrent.futures import ThreadPoolExecutor

_CACHE = {"ts": 0, "data": None}


def check(force: bool = False) -> dict:
    import time
    import positions as P
    import quant as Q

    if not force and _CACHE["data"] and time.time() - _CACHE["ts"] < 120:
        d = dict(_CACHE["data"])
        d["cached"] = True
        return d

    items = P.load_items()
    if not items:
        return {"ok": True, "items": [], "stopped": 0, "near": 0,
                "note": "没有持仓"}

    def one(it):
        code = it.get("code")
        out = {
            "code": code, "name": it.get("name") or code,
            "cost": it.get("cost"), "shares": it.get("shares"),
        }
        try:
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
            last = df.iloc[-1]
            price = float(last["close"])
            out["price"] = round(price, 2)
            out["pct"] = round(float(last.get("pct") or 0), 2)

            plan = {}
            try:
                plan = Q.trade_plan(df, 100000, 2.0) or {}
            except Exception:
                pass
            stop = (plan.get("stop") or {}).get("price")
            if not stop:
                # 没算出止损就用成本的 92%
                stop = round(float(it.get("cost") or price) * 0.92, 2)
            stop = float(stop)
            out["stop"] = round(stop, 2)
            out["gap"] = round((price / stop - 1) * 100, 2)

            # 浮亏
            cost = float(it.get("cost") or 0)
            sh = int(it.get("shares") or 0)
            if cost and sh:
                out["pnl"] = round((price - cost) * sh, 2)
                out["pnl_pct"] = round((price / cost - 1) * 100, 2)

            # 分级别
            if price <= stop:
                out["level"] = "stopped"
                out["action"] = f"已经跌破止损（现价 {price} ≤ 止损 {stop}），按纪律该走"
            elif out["gap"] < 3:
                out["level"] = "near"
                out["action"] = f"距止损只剩 {out['gap']}%，准备执行"
            elif out["gap"] < 8:
                out["level"] = "watch"
                out["action"] = f"距止损 {out['gap']}%，留意"
            else:
                out["level"] = "safe"
                out["action"] = ""
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {str(e)[:50]}"
            out["level"] = "unknown"
        return out

    with ThreadPoolExecutor(max_workers=min(len(items), 8)) as ex:
        results = list(ex.map(one, items))

    order = {"stopped": 0, "near": 1, "watch": 2, "safe": 3, "unknown": 9}
    results.sort(key=lambda x: order.get(x.get("level"), 9))

    out = {
        "ok": True,
        "items": results,
        "stopped": len([x for x in results if x.get("level") == "stopped"]),
        "near": len([x for x in results if x.get("level") == "near"]),
        "watch": len([x for x in results if x.get("level") == "watch"]),
        "safe": len([x for x in results if x.get("level") == "safe"]),
        "cached": False,
    }
    _CACHE["ts"] = time.time()
    _CACHE["data"] = out
    return out


def push(r: dict = None) -> dict:
    """把止损情况推送到企业微信（只推需要处理的）"""
    import notify as NT

    if r is None:
        r = check(force=True)

    urgent = [x for x in (r.get("items") or [])
              if x.get("level") in ("stopped", "near")]
    if not urgent:
        return {"ok": True, "sent": False,
                "msg": f"没有需要提醒的（{r.get('safe', 0)} 只安全）"}

    lines = []
    if r.get("stopped"):
        lines.append(f"## 🔴 {r['stopped']} 只已跌破止损\n")
        for x in urgent:
            if x.get("level") != "stopped":
                continue
            lines.append(f"**{x['name']} {x['code']}**")
            lines.append(f"> 现价 {x.get('price')} ≤ 止损 {x.get('stop')}")
            lines.append(f"> 浮亏 {x.get('pnl', 0)} 元（{x.get('pnl_pct', 0)}%）")
            lines.append(f"> {x.get('action')}\n")

    if r.get("near"):
        lines.append(f"## 🟠 {r['near']} 只快到止损\n")
        for x in urgent:
            if x.get("level") != "near":
                continue
            lines.append(f"**{x['name']} {x['code']}**")
            lines.append(f"> 现价 {x.get('price')}，距止损 {x.get('gap')}%")
            lines.append(f"> {x.get('action')}\n")

    lines.append(f"\n> 检查时间 {__import__('time').strftime('%Y-%m-%d %H:%M')}")

    try:
        res = NT.send("⚠️ 止损提醒", "\n".join(lines))
        return {"ok": True, "sent": True, "urgent": len(urgent), "result": res}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:150]}"}
