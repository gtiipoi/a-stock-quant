# -*- coding: utf-8 -*-
"""
corporate.py —— 公司行为（限售解禁 / 股东增减持）
================================================================
两个「排雷」用途：
    限售解禁   未来有多少股要解禁 —— 解禁前股价通常承压
    股东增减持 大股东在买还是在卖 —— 比研报靠谱

数据源：
    解禁      东财 stock_restricted_release_queue_em / summary_em
    增减持    巨潮 stock_share_change_all_cninfo（股本变动，含增发/回购/减持）
              注：akshare 没有干净的「股东增减持」接口，用股本变动+股东户数替代
"""

import time
import threading
from datetime import date, timedelta

import pandas as pd

_CACHE = {}
_LOCK = threading.Lock()


def _cached(key, ttl, fn):
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    with _LOCK:
        _CACHE[key] = (time.time(), v)
    return v


def _opt_num(v, nd=2):
    try:
        f = float(v)
        if pd.isna(f):
            return None
        return round(f, nd)
    except Exception:
        return None


def _num(v, d=0.0, nd=2):
    r = _opt_num(v, nd)
    return d if r is None else r


# ══════════════════════════════════════════════════════════════
#  ① 限售解禁
# ══════════════════════════════════════════════════════════════
def unlock(code: str, ttl: int = 43200) -> dict:
    """单只票的解禁批次 + 风险判断"""
    code = str(code).zfill(6)

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_restricted_release_queue_em(symbol=code)
        except Exception as e:
            return {"ok": False, "error": f"解禁接口失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": "这只票没有限售解禁记录"}

        rows = []
        today = date.today()
        for _, r in df.iterrows():
            d = r.get("解禁时间")
            try:
                dstr = str(d)[:10]
                days_left = (pd.to_datetime(d).date() - today).days
            except Exception:
                dstr, days_left = str(d)[:10], None

            rows.append({
                "date": dstr,
                "days_left": days_left,
                "holders": _opt_num(r.get("解禁股东数"), 0),
                "shares": _opt_num(r.get("解禁数量"), 0),
                "actual_shares": _opt_num(r.get("实际解禁数量"), 0),
                "value_yi": round((_opt_num(r.get("实际解禁数量市值"), 0) or 0) / 1e8, 2),
                "pct_total": _opt_num(r.get("占总市值比例")),
                "pct_float": _opt_num(r.get("占流通市值比例")),
            })

        rows.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 0))
        for x in rows:
            if x["days_left"] is not None and x["days_left"] < 0:
                x["done"] = True
        future = [x for x in rows if x["days_left"] is not None and x["days_left"] >= 0]
        past = [x for x in rows if x.get("done")]

        # 风险判断：未来 3 个月内解禁占流通市值 > 5% 就算重
        near = [x for x in future if x["days_left"] <= 90]
        risk_pct = sum((x.get("pct_float") or 0) for x in near) * 100

        if not future:
            verdict = "没有未来解禁安排，这块不用操心"
            level = "safe"
        elif risk_pct >= 10:
            verdict = (f"未来 3 个月有 {len(near)} 批解禁，合计占流通市值 {risk_pct:.1f}% —— "
                       f"这是明显的砸盘压力，提前躲")
            level = "high"
        elif risk_pct >= 5:
            verdict = f"未来 3 个月解禁占流通 {risk_pct:.1f}% —— 有一定压力，注意解禁日前后"
            level = "medium"
        elif risk_pct > 0:
            verdict = f"未来 3 个月解禁占流通 {risk_pct:.1f}% —— 压力不大"
            level = "low"
        else:
            verdict = "未来 3 个月没有解禁"
            level = "safe"

        return {
            "ok": True, "available": True,
            "code": code, "batches": rows[:12],
            "future_count": len(future),
            "near_count": len(near),
            "risk_pct": round(risk_pct, 2),
            "level": level,
            "verdict": verdict,
        }

    return _cached(f"unlock_{code}", ttl, fetch)


def unlock_calendar(days: int = 90, ttl: int = 43200) -> dict:
    """全市场未来解禁日历（哪些票要解禁）"""

    def fetch():
        import akshare as ak
        end = date.today() + timedelta(days=days)
        try:
            df = ak.stock_restricted_release_detail_em(
                start_date=date.today().strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"))
        except Exception as e:
            return {"ok": False, "error": f"解禁日历失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": f"未来 {days} 天没有解禁"}

        rows = []
        for _, r in df.iterrows():
            pct = _opt_num(r.get("占解禁前流通市值比例"))
            rows.append({
                "date": str(r.get("解禁时间") or "")[:10],
                "code": str(r.get("股票代码") or "").zfill(6),
                "name": str(r.get("股票简称") or ""),
                "type": str(r.get("限售股类型") or ""),
                "shares_yi": round((_opt_num(r.get("实际解禁数量"), 0) or 0) / 1e8, 3),
                "value_yi": round((_opt_num(r.get("实际解禁市值"), 0) or 0) / 1e8, 2),
                "pct_float": round(pct * 100, 2) if pct is not None else None,
            })
        rows.sort(key=lambda x: -(x.get("value_yi") or 0))
        heavy = [x for x in rows if (x.get("pct_float") or 0) >= 5]
        return {"ok": True, "available": True, "count": len(rows),
                "days": days, "items": rows[:60],
                "heavy": heavy[:20],
                "note": f"未来 {days} 天 {len(rows)} 笔解禁，其中 {len(heavy)} 笔占流通市值超 5%"}

    return _cached(f"unlock_cal_{days}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ② 股本变动（增发 / 回购 / 减持）
# ══════════════════════════════════════════════════════════════
def share_change(code: str, ttl: int = 86400) -> dict:
    """这只票的股本变动记录（巨潮）"""
    code = str(code).zfill(6)

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_share_change_all_cninfo(symbol="全部")
        except Exception as e:
            return {"ok": False, "error": f"股本变动接口失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": "没有股本变动数据"}

        # 找代码列
        code_col = None
        for c in ("代码", "股票代码", "证券代码"):
            if c in df.columns:
                code_col = c
                break
        if not code_col:
            return {"ok": False, "error": f"股本变动返回的列不认识：{list(df.columns)[:8]}"}

        df[code_col] = df[code_col].astype(str).str.zfill(6)
        sub = df[df[code_col] == code]
        if len(sub) == 0:
            return {"ok": True, "available": False,
                    "note": "这只票近期没有股本变动记录"}

        rows = []
        for _, r in sub.head(10).iterrows():
            rows.append({k: str(v)[:40] for k, v in r.to_dict().items()})
        return {"ok": True, "available": True, "count": len(sub), "items": rows,
                "note": "股本变动含增发/回购/减持/转增，要结合公告看具体原因"}

    return _cached(f"sharechg_{code}", ttl, fetch)


def summary(code: str) -> dict:
    """公司行为汇总"""
    u = unlock(code)
    sc = share_change(code)
    return {
        "ok": True, "code": code,
        "unlock": u,
        "share_change": sc,
        "verdict": u.get("verdict") or "",
    }
