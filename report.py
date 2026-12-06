# -*- coding: utf-8 -*-
"""
report.py —— 单股分析报告
================================================================
把散在 6 个页面的结论汇总成一页，可以打印成 PDF 或截图发人。
"""

import time
from concurrent.futures import ThreadPoolExecutor


def build(code: str) -> dict:
    code = str(code).zfill(6)
    out = {"ok": True, "code": code, "generated": time.strftime("%Y-%m-%d %H:%M")}

    def _basic():
        try:
            import quant as Q
            df = Q.compute_indicators(Q.ensure_columns(Q.load_data(code)))
            last = df.iloc[-1]
            prev = df.iloc[-2] if len(df) > 1 else last
            price = float(last["close"])
            sc, rating, sigs = Q.gen_signal(df)
            lv = Q.key_levels(df) or {}
            plan = {}
            try:
                plan = Q.trade_plan(df, 100000, 2.0) or {}
            except Exception:
                pass
            return {
                "name": Q.stock_name(code),
                "price": round(price, 2),
                "change_pct": round((price / float(prev["close"]) - 1) * 100, 2)
                if float(prev["close"]) else 0,
                "date": str(last.get("date"))[:10],
                "rating": rating, "score": sc, "signals": sigs or [],
                "ma5": round(float(last["ma5"]), 2) if last.get("ma5") == last.get("ma5") else None,
                "ma20": round(float(last["ma20"]), 2) if last.get("ma20") == last.get("ma20") else None,
                "ma60": round(float(last["ma60"]), 2) if last.get("ma60") == last.get("ma60") else None,
                "atr": lv.get("atr"),
                "resistance": lv.get("resistance") or [],
                "support": lv.get("support") or [],
                "stop": (plan.get("stop") or {}).get("price"),
                "target": (plan.get("primary_target") or {}).get("price"),
            }
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:60]}"}

    def _fin():
        try:
            import calendar_fin as CF
            r = CF.for_stocks([code])
            for x in (r.get("items") or []):
                if x.get("code") == code:
                    return {
                        "period": r.get("period"),
                        "performance": x.get("performance"),
                        "status": x.get("status"),
                        "first_plan": x.get("first_plan"),
                        "actual": x.get("actual"),
                    }
        except Exception:
            pass
        return None

    def _notice():
        try:
            import notice as NT
            r = NT.fetch(code, limit=12)
            return {
                "stat": r.get("stat"),
                "recent": (r.get("items") or [])[:8],
            }
        except Exception:
            return None

    def _repurchase():
        try:
            import notice as NT
            r = NT.repurchase(code)
            return r.get("main") if r.get("has") else None
        except Exception:
            return None

    def _sector():
        try:
            import sector
            return sector.stock_sector(code)
        except Exception:
            return None

    def _chips():
        try:
            import chips
            return chips.cyq(code) if hasattr(chips, "cyq") else None
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=6) as ex:
        fs = {
            "basic": ex.submit(_basic),
            "fin": ex.submit(_fin),
            "notice": ex.submit(_notice),
            "repurchase": ex.submit(_repurchase),
            "sector": ex.submit(_sector),
            "chips": ex.submit(_chips),
        }
        for k, f in fs.items():
            try:
                out[k] = f.result(timeout=180)
            except Exception:
                out[k] = None

    # 一句话结论
    out["conclusion"] = _conclude(out)
    return out


def _conclude(r: dict) -> str:
    b = r.get("basic") or {}
    fin = (r.get("fin") or {}).get("performance") or {}
    rp = r.get("repurchase")

    parts = []

    sc = b.get("score") or 0
    if sc >= 4:
        parts.append("技术面偏强")
    elif sc <= -4:
        parts.append("技术面偏空")
    else:
        parts.append(f"技术面{b.get('rating') or '中性'}")

    py = fin.get("profit_yoy")
    if py is not None:
        if py < -100:
            parts.append(f"业绩暴雷（净利同比 {py:.0f}%）")
        elif py < 0:
            parts.append(f"业绩下滑（{py:.0f}%）")
        elif py > 50:
            parts.append(f"业绩高增（+{py:.0f}%）")

    if rp:
        parts.append(f"公司在回购（上限 {rp.get('price_high')} 元）")

    stop = b.get("stop")
    price = b.get("price")
    if stop and price:
        gap = (price / stop - 1) * 100
        if gap < 5:
            parts.append(f"距止损仅 {gap:.1f}%")
        elif gap > 20:
            parts.append(f"距止损还有 {gap:.0f}%")

    return "，".join(parts) if parts else "数据不足，无法给出结论"
