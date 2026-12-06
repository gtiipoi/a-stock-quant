# -*- coding: utf-8 -*-
"""
holders.py —— 筹码集中度（股东户数 + 机构调研）
================================================================
CYQ 看的是「成本分布」（价格维度），这里看的是「持有者分布」（人数维度）——
两个维度互补，缺一个就不完整。

核心逻辑：
    股东户数减少 + 股价上涨  → 筹码在集中，主力在吸筹（最看好）
    股东户数暴增 + 股价上涨  → 散户在接盘（最危险）
    股东户数减少 + 股价下跌  → 洗盘或阴跌（看不清）
    股东户数暴增 + 股价下跌  → 越跌越买（摊平型散户，继续跌）

    机构调研 = 有人来看 → 关注度。密集调研常是炒作前兆，
    但**调研不等于买入**，只是"有人在研究"。

数据源（akshare，已实测）：
    stock_zh_a_gdhs              全市场最新一期（5584 只）
    stock_zh_a_gdhs_detail_em    单只历史 42 期
    stock_jgdy_tj_em             按日期拉调研记录（每日约 2655 条）
"""

import time
from datetime import date, timedelta

import numpy as np
import pandas as pd

_CACHE = {}


def _num(v, default=0, nd=2):
    """安全转数字：NaN/None/异常都返回 default"""
    try:
        f = float(v)
        if pd.isna(f):
            return default
        return round(f, nd)
    except Exception:
        return default


def _int(v, default=0):
    try:
        f = float(v)
        if pd.isna(f):
            return default
        return int(f)
    except Exception:
        return default


def _cached(key, ttl, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _CACHE[key] = (time.time(), v)
    return v


# ══════════════════════════════════════════════════════════════
#  股东户数
# ══════════════════════════════════════════════════════════════
def gdhs_history(code: str, ttl: int = 3600) -> dict:
    """单只股票的股东户数历史（42 期，季度披露）"""
    code = str(code).zfill(6)

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_zh_a_gdhs_detail_em(symbol=code)
        except Exception as e:
            return {"ok": False, "error": f"股东户数接口失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": "该股没有股东户数数据"}

        df = df.rename(columns={
            "股东户数统计截止日": "date", "股东户数-本次": "holders",
            "股东户数-上次": "holders_prev", "股东户数-增减": "delta",
            "股东户数-增减比例": "delta_pct", "区间涨跌幅": "price_chg",
            "户均持股市值": "avg_value", "户均持股数量": "avg_shares",
            "总市值": "mktcap",
        })
        for c in ("holders", "holders_prev", "delta", "delta_pct", "price_chg",
                  "avg_value", "avg_shares", "mktcap"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        df["date"] = df["date"].astype(str).str.slice(0, 10)
        df = df.dropna(subset=["holders"]).sort_values("date").reset_index(drop=True)
        if len(df) == 0:
            return {"ok": True, "available": False, "note": "无有效数据"}

        rows = []
        for _, r in df.tail(12).iterrows():
            rows.append({
                "date": r["date"],
                "holders": int(r["holders"]),
                "delta": int(r["delta"]) if pd.notna(r.get("delta")) else None,
                "delta_pct": round(float(r["delta_pct"]), 2) if pd.notna(r.get("delta_pct")) else None,
                "price_chg": round(float(r["price_chg"]), 2) if pd.notna(r.get("price_chg")) else None,
                "avg_value": round(float(r["avg_value"]), 0) if pd.notna(r.get("avg_value")) else None,
            })

        last = df.iloc[-1]
        # 连续减少期数
        streak = 0
        for i in range(len(df) - 1, 0, -1):
            d = df["delta"].iloc[i]
            if pd.notna(d) and d < 0:
                streak += 1
            else:
                break

        # 近 4 期累计变化
        n4 = min(4, len(df))
        chg4 = None
        if len(df) > n4:
            base = df["holders"].iloc[-1 - n4]
            if base and base > 0:
                chg4 = round((df["holders"].iloc[-1] / base - 1) * 100, 2)

        return {
            "ok": True, "available": True, "periods": len(df),
            "latest": {
                "date": str(last["date"]),
                "holders": int(last["holders"]),
                "delta": int(last["delta"]) if pd.notna(last.get("delta")) else None,
                "delta_pct": round(float(last["delta_pct"]), 2) if pd.notna(last.get("delta_pct")) else None,
                "price_chg": round(float(last["price_chg"]), 2) if pd.notna(last.get("price_chg")) else None,
                "avg_value": round(float(last["avg_value"]), 0) if pd.notna(last.get("avg_value")) else None,
            },
            "streak_down": streak,
            "chg_last4": chg4,
            "history": rows,
        }

    r = _cached(f"gdhs_{code}", ttl, fetch)
    r["code"] = code
    return r


def gdhs_board(sort: str = "concentrate", limit: int = 40, ttl: int = 3600) -> dict:
    """全市场股东户数榜

    sort:
        concentrate  户数减少最多（筹码集中）
        disperse     户数增加最多（筹码分散/散户涌入）
    """
    def fetch():
        import akshare as ak
        try:
            df = ak.stock_zh_a_gdhs(symbol="最新")
        except Exception as e:
            return {"ok": False, "error": f"接口失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": False, "error": "返回空"}

        for c in ("股东户数-增减比例", "户均持股市值", "最新价", "涨跌幅", "总市值"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["股东户数-增减比例"])
        # 过滤极端值和新股：变化超 ±50% 的多是上市初期，户数太小的基数不可比
        df = df[df["股东户数-增减比例"].abs() < 50]
        if "股东户数-本次" in df.columns:
            df["股东户数-本次"] = pd.to_numeric(df["股东户数-本次"], errors="coerce")
            df = df[df["股东户数-本次"] >= 8000]
        # 排除北交所（流动性差、户数基数小）
        df["代码"] = df["代码"].astype(str).str.zfill(6)
        df = df[~df["代码"].str.startswith(("8", "4", "92"))]

        asc = sort == "concentrate"
        d = df.sort_values("股东户数-增减比例", ascending=asc).head(max(10, min(limit, 200)))

        rows = []
        for _, r in d.iterrows():
            rows.append({
                "code": str(r.get("代码") or "").zfill(6),
                "name": str(r.get("名称") or ""),
                "price": _num(r.get("最新价")),
                "pct": _num(r.get("涨跌幅")),
                "holders": _int(r.get("股东户数-本次")),
                "delta_pct": _num(r.get("股东户数-增减比例")),
                "price_chg": _num(r.get("区间涨跌幅")),
                "avg_value": _num(r.get("户均持股市值"), nd=0),
            })
        return {"ok": True, "total": len(df), "items": rows, "sort": sort}

    return _cached(f"gdhs_board_{sort}_{limit}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  机构调研
# ══════════════════════════════════════════════════════════════
def jgdy_recent(days: int = 15, ttl: int = 7200) -> dict:
    """近 N 天的机构调研记录（按股票聚合）"""
    def fetch():
        import akshare as ak

        frames = []
        today = date.today()
        # 拉近 N 天（接口按日期给全市场，一天一次请求）
        for i in range(0, min(days + 3, 20)):
            d = today - timedelta(days=i)
            for fmt in (d.strftime("%Y%m%d"),):
                try:
                    df = ak.stock_jgdy_tj_em(date=fmt)
                    if df is not None and len(df) > 0:
                        df["_d"] = d.strftime("%Y-%m-%d")
                        frames.append(df)
                except Exception:
                    continue
                break

        if not frames:
            return {"ok": False, "error": f"近 {days} 天没有调研记录"}

        all_df = pd.concat(frames, ignore_index=True)
        all_df["代码"] = all_df["代码"].astype(str).str.zfill(6)
        all_df["接待机构数量"] = pd.to_numeric(all_df["接待机构数量"], errors="coerce")

        # 按股票聚合
        agg = all_df.groupby("代码").agg(
            name=("名称", "first"),
            times=("接待机构数量", "size"),
            inst_total=("接待机构数量", "sum"),
            last_date=("接待日期", "max"),
        ).reset_index()

        agg = agg.sort_values(["inst_total", "times"], ascending=False)

        rows = []
        for _, r in agg.head(120).iterrows():
            rows.append({
                "code": r["代码"],
                "name": str(r.get("name") or ""),
                "times": _int(r["times"]),
                "inst_total": _int(r["inst_total"]),
                "last_date": str(r.get("last_date") or "")[:10],
            })

        return {"ok": True, "days": days, "total_records": len(all_df),
                "stock_count": len(agg), "items": rows}

    return _cached(f"jgdy_{days}", ttl, fetch)


def jgdy_stock(code: str, days: int = 15) -> dict:
    """单只股票的调研记录"""
    code = str(code).zfill(6)
    r = jgdy_recent(days=days)
    if not r.get("ok"):
        return {"ok": True, "found": False, "note": r.get("error", "")}

    for x in r["items"]:
        if x["code"] == code:
            return {"ok": True, "found": True, **x, "window_days": days}
    return {"ok": True, "found": False,
            "note": f"近 {days} 天没有机构调研记录（也可能是没进前 120 名）"}


# ══════════════════════════════════════════════════════════════
#  综合判断
# ══════════════════════════════════════════════════════════════
def chip_concentration(code: str) -> dict:
    """筹码集中度综合判断（股东户数 + 机构调研）"""
    g = gdhs_history(code)
    j = jgdy_stock(code, days=15)

    if not g.get("available"):
        return {"ok": True, "available": False,
                "note": g.get("note") or g.get("error") or "没有股东户数数据"}

    latest = g["latest"]
    dp = latest.get("delta_pct") or 0
    pc = latest.get("price_chg") or 0
    streak = g.get("streak_down") or 0
    chg4 = g.get("chg_last4")

    # ── 先看近 4 期累计（比单期更能说明趋势）──
    if chg4 is not None and chg4 > 50:
        level = "分散加剧"
        verdict = (f"近一年户数累计增加 {chg4:.0f}%，筹码严重分散 —— "
                   f"散户在持续接盘；户均持股市值大概率也在缩水，说明大錢在派发")
        extra = f"（最新一期 {dp:+.1f}%）"
    elif chg4 is not None and chg4 < -20:
        level = "持续集中"
        verdict = f"近一年户数累计减少 {abs(chg4):.0f}%，筹码在持续集中 —— 主力吸筹特征"
        extra = f"（最新一期 {dp:+.1f}%）"
    else:
        # ── 四象限判断 ──
        if dp < -3 and pc > -5:
            level, verdict = "集中", f"户数减少 {abs(dp)}%、股价 {'涨' if pc > 0 else '稳'} —— 筹码在向少数人集中，主力吸筹的典型特征"
        elif dp < -3 and pc <= -5:
            level, verdict = "洗盘", f"户数减少 {abs(dp)}% 但股价跌 {abs(pc)}% —— 可能是洗盘，也可能是阴跌中散户割肉，要等企稳"
        elif dp > 20 and pc > 10:
            level, verdict = "危险", f"户数暴增 {dp}%、股价涨 {pc}% —— 散户在接盘，这是最典型的出货特征"
        elif dp > 20 and pc <= 0:
            level, verdict = "越跌越买", f"户数增 {dp}% 但股价跌 {abs(pc)}% —— 散户在摊平，通常还要跌"
        elif dp > 5:
            level, verdict = "分散", f"户数增加 {dp}% —— 筹码在分散，散户进场"
        else:
            level, verdict = "平稳", f"户数变化 {dp:+.1f}%，基本稳定"
        # 连续减少加成
        extra = f"（已连续 {streak} 期减少）" if streak >= 2 else ""

    # 机构调研
    jg_note = ""
    if j.get("found"):
        jg_note = (f"近 15 天有 {j['times']} 次调研、累计 {j['inst_total']} 家机构，"
                   f"最近一次 {j['last_date']}")
    else:
        jg_note = j.get("note", "近 15 天没有机构调研")

    return {
        "ok": True, "available": True, "code": code,
        "level": level, "verdict": verdict + extra,
        "holders": latest["holders"],
        "delta": latest["delta"],
        "delta_pct": dp,
        "price_chg": pc,
        "avg_value": latest.get("avg_value"),
        "streak_down": streak,
        "chg_last4": g.get("chg_last4"),
        "period": latest["date"],
        "history": g.get("history", []),
        "jgdy": j,
        "jgdy_note": jg_note,
        "note": ("股东户数是季度披露，有滞后；机构调研只代表有人关注，不代表会买。"
                 "两个指标都要和股价走势配合看。"),
    }
