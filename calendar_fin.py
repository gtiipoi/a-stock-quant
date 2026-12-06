# -*- coding: utf-8 -*-
"""
calendar_fin.py —— 财报日历
================================================================
解决的问题：买了票不知道哪天出业绩。财报前一天进去，第二天暴雷 —— 最常见的坑。

三个数据：
    预约披露  巨潮 stock_report_disclosure（5579 只，非东财）
    业绩报表  东财 stock_yjbb_em（已披露的实际数字）
    业绩快报  东财 stock_yjkb_em（比正式报告早几天）

用法：
    给持仓/自选股，列出它们的披露计划 + 是否已出
"""

import time
import threading
from datetime import date, datetime

import pandas as pd

_CACHE = {}
_LOCK = threading.Lock()

# 报告期（按时间倒序，最近的在前）
PERIODS = ["2026三季", "2026中报", "2026一季", "2025年报",
           "2025三季", "2025中报", "2025一季"]

# 报告期 → 大致披露窗口
PERIOD_DESC = {
    "2026年报": "年报（次年 1~4 月披露）",
    "2026三季": "三季报（10 月披露）",
    "2026中报": "半年报（7~8 月披露）",
    "2026一季": "一季报（4 月披露）",
}


def _cached(key, ttl, fn):
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    with _LOCK:
        _CACHE[key] = (time.time(), v)
    return v


def _d(v):
    """日期转字符串"""
    try:
        if pd.isna(v):
            return None
        return str(v)[:10]
    except Exception:
        return None


def _days(dstr):
    """距今天几天（正数=未来）"""
    if not dstr:
        return None
    try:
        d = datetime.strptime(dstr, "%Y-%m-%d").date()
        return (d - date.today()).days
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
#  ① 预约披露时间表（巨潮，全市场）
# ══════════════════════════════════════════════════════════════
def disclosure_table(period: str = None, ttl: int = 43200) -> dict:
    """某个报告期的全市场预约披露时间

    period 形如 '2026三季' / '2025年报'
    """
    def fetch():
        import akshare as ak

        # 从最近开始试，找到有数据的期
        periods = [period] if period else PERIODS
        last_err = ""
        for p in periods:
            try:
                df = ak.stock_report_disclosure(market="沪深京", period=p)
                if df is None or len(df) == 0:
                    continue
                df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)

                rows = []
                for _, r in df.iterrows():
                    rows.append({
                        "code": str(r.get("股票代码") or ""),
                        "name": str(r.get("股票简称") or ""),
                        "first_plan": _d(r.get("首次预约")),
                        "changed": _d(r.get("初次变更") or r.get("二次变更") or r.get("三次变更")),
                        "actual": _d(r.get("实际披露")),
                    })
                return {"ok": True, "period": p, "desc": PERIOD_DESC.get(p, p),
                        "count": len(rows), "items": rows}
            except Exception as e:
                last_err = f"{type(e).__name__}: {str(e)[:60]}"
                continue
        return {"ok": False, "error": f"拿不到披露时间表（试了 {len(periods)} 个报告期）：{last_err}"}

    return _cached(f"disc_{period or 'auto'}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ② 业绩报表（已披露的实际数字）
# ══════════════════════════════════════════════════════════════
def performance(period_date: str = "20260930", ttl: int = 43200) -> dict:
    """某期的业绩报表（每股收益/营收/净利润/同比）——含磁盘缓存"""
    import os

    def fetch():
        import akshare as ak
        # 先试磁盘
        disk = None
        try:
            import config
            dp = os.path.join(config.CACHE_DIR, f"yjbb_{period_date}.pkl")
            if os.path.exists(dp) and time.time() - os.path.getmtime(dp) < ttl:
                import pandas as pd
                disk = pd.read_pickle(dp)
        except Exception:
            disk = None
        if disk is not None and len(disk):
            df = disk
        else:
            try:
                df = ak.stock_yjbb_em(date=period_date)
                try:
                    import config
                    dp = os.path.join(config.CACHE_DIR, f"yjbb_{period_date}.pkl")
                    df.to_pickle(dp)
                except Exception:
                    pass
            except Exception as e:
                return {"ok": False, "error": f"业绩报表失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": "这期还没有业绩报表"}

        df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
        rows = {}
        for _, r in df.iterrows():
            code = str(r.get("股票代码") or "")
            rows[code] = {
                "code": code,
                "name": str(r.get("股票简称") or ""),
                "eps": _n(r.get("每股收益")),
                "revenue_yi": _n(r.get("营业总收入-营业总收入"), 1e8),
                "revenue_yoy": _n(r.get("营业总收入-同比增长")),
                "profit_yi": _n(r.get("净利润-净利润"), 1e8),
                "profit_yoy": _n(r.get("净利润-同比增长")),
                "roe": _n(r.get("净资产收益率")),
            }
        return {"ok": True, "available": True, "date": period_date,
                "count": len(rows), "by_code": rows}

    return _cached(f"perf_{period_date}", ttl, fetch)


def _n(v, div=1):
    try:
        f = float(v)
        if pd.isna(f):
            return None
        return round(f / div, 3 if div == 1 else 2)
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
#  ③ 给一组股票查财报计划
# ══════════════════════════════════════════════════════════════
def for_stocks(codes: list) -> dict:
    """给定股票列表，返回它们的财报披露计划"""
    codes = [str(c).zfill(6) for c in codes if c]
    if not codes:
        return {"ok": True, "items": [], "note": "没有持仓或自选股"}

    disc = disclosure_table()
    perf = performance()

    if not disc.get("ok"):
        return {"ok": False, "error": disc.get("error")}

    by_code = {}
    for x in disc["items"]:
        by_code[x["code"]] = x

    perf_map = (perf.get("by_code") or {}) if perf.get("ok") else {}

    items = []
    for c in codes:
        d = by_code.get(c)
        p = perf_map.get(c)
        if not d and not p:
            items.append({"code": c, "found": False})
            continue

        first = (d or {}).get("first_plan")
        actual = (d or {}).get("actual")
        days_left = _days(first) if first and not actual else None

        # 状态判断
        if actual:
            status, level = "已披露", "done"
        elif days_left is not None and days_left < 0:
            status, level = f"已过预约日但没披露（延后 {abs(days_left)} 天）", "late"
        elif days_left is not None and days_left <= 7:
            status, level = f"{days_left} 天后披露 ⚠", "soon"
        elif days_left is not None:
            status, level = f"{days_left} 天后披露", "upcoming"
        else:
            status, level = "时间待定", "unknown"

        items.append({
            "code": c,
            "name": (d or p or {}).get("name", ""),
            "found": True,
            "period": disc["period"],
            "first_plan": first,
            "actual": actual,
            "days_left": days_left,
            "status": status,
            "level": level,
            "performance": p,
        })

    # 排序：即将披露的在前
    order = {"late": 0, "soon": 1, "upcoming": 2, "unknown": 3, "done": 4}
    items.sort(key=lambda x: (order.get(x.get("level"), 9), x.get("days_left") or 999))

    soon = [x for x in items if x.get("level") in ("soon", "late")]
    return {
        "ok": True,
        "period": disc["period"],
        "period_desc": disc.get("desc", ""),
        "count": len(items),
        "items": items,
        "soon": soon,
        "summary": (f"{len(soon)} 只票一周内要出财报，注意时点风险" if soon
                    else f"{disc['period']} 没有临近披露的票"),
        "note": "预约时间是公司自己报的，可能变更；填了「实际披露」就说明已经出了",
    }


def upcoming(days: int = 30, ttl: int = 43200) -> dict:
    """未来 N 天要披露的全市场名单"""

    def fetch():
        disc = disclosure_table()
        if not disc.get("ok"):
            return disc

        rows = []
        for x in disc["items"]:
            if x.get("actual"):
                continue
            dl = _days(x.get("first_plan"))
            if dl is None or dl < 0 or dl > days:
                continue
            rows.append({
                "code": x["code"], "name": x["name"],
                "date": x["first_plan"], "days_left": dl,
            })
        rows.sort(key=lambda x: x["days_left"])
        return {"ok": True, "days": days, "count": len(rows),
                "period": disc["period"], "items": rows[:200]}

    return _cached(f"up_{days}", ttl, fetch)
