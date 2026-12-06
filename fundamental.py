# -*- coding: utf-8 -*-
"""
fundamental.py —— 基本面
================================================================
职责：公司资料 / 主营业务 / 财务报表 / 资金与量价
不负责：行情与指标(quant.py, market.py)、HTTP 路由(webapp.py)

数据源（实测可用，均非东财 push2）：
    公司概况  巨潮资讯 ak.stock_profile_cninfo      （所属行业、主营业务、机构简介、上市日期）
    主营构成  同花顺   ak.stock_zyjs_ths            （主营/产品/经营范围）
    财务摘要  新浪     ak.stock_financial_abstract   （12 项核心指标 × 多年多期）
    资金量价  新浪日线自算（东财主力资金接口限流，降级处理并在界面注明）
"""
import datetime as dt
import json
import os
import time

import numpy as np
import pandas as pd

import config

# 公司资料几乎不变：内存 1 小时 + 磁盘 7 天，避免每次分析都去请求巨潮
_PROFILE_MEM = {}
PROFILE_MEM_TTL = 3600
PROFILE_DISK_TTL = 7 * 86400


def _fmt(v, nd=2):
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return round(float(v), nd)
    except Exception:
        return None


def _period_label(p):
    """20260930 -> 2026Q3 / 20261231 -> 2025年报（年报归属上一年）"""
    p = str(p)
    y, md = p[:4], p[4:8]
    m = {"0331": "Q1", "0630": "Q2", "0930": "Q3", "1231": "年报"}
    return f"{y}{m.get(md, md)}"


# ---------------- 公司资料 ----------------
def company_profile(code, use_cache=True):
    """公司资料（带缓存：内存 1h + 磁盘 7d）。数据源：巨潮资讯 + 同花顺。"""
    code = str(code).zfill(6)
    now = time.time()
    disk = os.path.join(config.CACHE_DIR, f"profile_{code}.json")

    if use_cache:
        hit = _PROFILE_MEM.get(code)
        if hit and now - hit[0] < PROFILE_MEM_TTL:
            return hit[1]
        if os.path.exists(disk) and now - os.path.getmtime(disk) < PROFILE_DISK_TTL:
            try:
                with open(disk, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if cached.get("ok"):
                    _PROFILE_MEM[code] = (now, cached)
                    return cached
            except Exception:
                pass

    out = {"code": code, "ok": True, "sources": []}

    # 巨潮：公司概况
    try:
        import akshare as ak
        df = ak.stock_profile_cninfo(symbol=code)
        if df is not None and len(df):
            r = df.iloc[0].to_dict()
            def g(k, cut=None):
                v = r.get(k)
                if v is None or (isinstance(v, float) and np.isnan(v)):
                    return None
                s = str(v).strip()
                if s in ("", "nan", "None"):
                    return None
                return s[:cut] if cut else s
            out.update({
                "full_name": g("公司名称"),
                "short_name": g("A股简称"),
                "industry": g("所属行业"),
                "market": g("所属市场"),
                "legal_person": g("法人代表"),
                "reg_capital": g("注册资金"),
                "founded": g("成立日期", 10),
                "listed": g("上市日期", 10),
                "website": g("官方网站"),
                "email": g("电子邮箱"),
                "phone": g("联系电话"),
                "address": g("办公地址") or g("注册地址"),
                "main_business": g("主营业务"),
                "scope": g("经营范围", 400),
                "intro": g("机构简介", 700),
                "indexes": g("入选指数", 200),
            })
            out["sources"].append("巨潮资讯")
    except Exception as e:
        out["profile_error"] = f"{type(e).__name__}: {str(e)[:120]}"

    # 同花顺：主营构成
    try:
        import akshare as ak
        d2 = ak.stock_zyjs_ths(symbol=code)
        if d2 is not None and len(d2):
            r2 = d2.iloc[0].to_dict()
            out["main_business_ths"] = (str(r2.get("主营业务")).strip()
                                        if r2.get("主营业务") else None)
            out["products"] = str(r2.get("产品名称")).strip() if r2.get("产品名称") else None
            out["product_type"] = str(r2.get("产品类型")).strip() if r2.get("产品类型") else None
            if not out.get("main_business"):
                out["main_business"] = out["main_business_ths"]
            out["sources"].append("同花顺")
    except Exception:
        pass

    # 行业/板块：东财行业接口限流，用巨潮行业兜底（已有 industry）
    if not out.get("industry"):
        out["industry"] = "未知（东财行业接口限流）"

    # 落盘 + 内存缓存
    try:
        with open(disk, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
    except Exception:
        pass
    _PROFILE_MEM[code] = (now, out)
    return out


def profile_brief(code):
    """给单股分析页用的精简名片（一次分析顺手带上，不额外等待）"""
    p = company_profile(code)
    return {
        "full_name": p.get("full_name"),
        "industry": p.get("industry"),
        "market": p.get("market"),
        "listed": p.get("listed"),
        "main_business": (p.get("main_business") or p.get("main_business_ths") or "")[:140] or None,
        "products": p.get("products"),
        "legal_person": p.get("legal_person"),
    }


# ---------------- 财务报表 ----------------
CORE_INDICATORS = [
    ("营业总收入", "亿元", 1e8),
    ("归母净利润", "亿元", 1e8),
    ("扣非净利润", "亿元", 1e8),
    ("经营现金流量净额", "亿元", 1e8),
    ("毛利率", "%", 1),
    ("销售净利率", "%", 1),
    ("净资产收益率(ROE)", "%", 1),
    ("资产负债率", "%", 1),
    ("期间费用率", "%", 1),
    ("基本每股收益", "元", 1),
    ("每股净资产", "元", 1),
    ("商誉", "亿元", 1e8),
]


def financials(code, periods=config.DEFAULT_PERIODS):
    """财报摘要：近 N 期核心指标 + 同比"""
    code = str(code).zfill(6)
    out = {"code": code, "ok": True}
    try:
        import akshare as ak
        df = ak.stock_financial_abstract(symbol=code)
    except Exception as e:
        return {"ok": False, "error": f"财务摘要拉取失败 {type(e).__name__}: {str(e)[:120]}"}

    if df is None or len(df) == 0:
        return {"ok": False, "error": "无财务数据"}

    cols = [c for c in df.columns if c not in ("选项", "指标")]
    # 期次降序，取最近 periods 期
    cols = sorted(cols, reverse=True)[:periods]
    out["periods"] = cols
    out["labels"] = [_period_label(c) for c in cols]

    series, meta = {}, {}
    for ind, unit, scale in CORE_INDICATORS:
        rows = df[df["指标"] == ind]
        if rows.empty:
            continue
        row = rows.iloc[0]
        vals = []
        for c in cols:
            v = row.get(c)
            v = _fmt(v, 2)
            if v is not None:
                v = round(v / scale, 2) if scale != 1 else v
            vals.append(v)
        series[ind] = vals
        meta[ind] = unit
    out["series"] = series
    out["units"] = meta

    # 同比（与去年同期比）
    yoy = {}
    if cols:
        latest = cols[0]
        last_year = str(int(latest[:4]) - 1) + latest[4:]
        if last_year in df.columns:
            for ind in ("营业总收入", "归母净利润"):
                rows = df[df["指标"] == ind]
                if rows.empty:
                    continue
                cur_v = _fmt(rows.iloc[0].get(latest))
                ly_v = _fmt(rows.iloc[0].get(last_year))
                if cur_v and ly_v and ly_v != 0:
                    yoy[ind] = round((cur_v / ly_v - 1) * 100, 2)
        out["yoy_period"] = f"{_period_label(latest)} vs {_period_label(last_year)}"
    out["yoy"] = yoy

    # 最新一期快照
    latest_snap = {}
    for ind in series:
        latest_snap[ind] = {"value": series[ind][0] if series[ind] else None,
                            "unit": meta.get(ind, "")}
    out["latest"] = latest_snap
    out["latest_period"] = out["labels"][0] if out["labels"] else None
    return out


# ---------------- 资金 / 量价 ----------------
_MAIN_FUND_CACHE = {}
_MAIN_FUND_TTL = 600          # 主力资金 10 分钟
_LHB_CACHE = {"at": 0, "tables": {}}
_LHB_TTL = 3600               # 龙虎榜统计 1 小时


def _market_of(code):
    c = str(code).zfill(6)
    if c.startswith("6"):
        return "sh"
    if c.startswith(("0", "3")):
        return "sz"
    if c.startswith(("4", "8")):
        return "bj"
    return "sh"


def main_fund(code, days=20):
    """主力资金（东方财富资金流，非 push2 行情接口，实测可用）
    返回近 N 日主力/超大单/大单净流入趋势与累计。
    失败时只缓存 60 秒，避免限流恢复后长时间显示"不可用"。
    """
    code = str(code).zfill(6)
    now = time.time()
    hit = _MAIN_FUND_CACHE.get(code)
    if hit:
        ttl = hit[2] if len(hit) > 2 else _MAIN_FUND_TTL
        if now - hit[0] < ttl:
            return hit[1]

    out = {"available": False}
    try:
        import akshare as ak
        df = ak.stock_fund_flow_individual_hist_em(symbol=code, market=_market_of(code))
        if df is None or len(df) == 0:
            raise RuntimeError("无数据")
        df = df.tail(max(days, 20)).reset_index(drop=True)

        def col(name):
            return pd.to_numeric(df[name], errors="coerce") if name in df.columns else None

        main = col("主力净流入-净额")
        super_l = col("超大单净流入-净额")
        large = col("大单净流入-净额")
        mid = col("中单净流入-净额")
        small = col("小单净流入-净额")
        main_pct = col("主力净流入-净占比")

        def s(series, n):
            if series is None:
                return None
            v = series.tail(n).sum()
            return round(float(v) / 1e8, 3) if not pd.isna(v) else None

        out = {
            "available": True,
            "days": len(df),
            "source": "东方财富资金流（超大单+大单口径）",
            "net_1d": s(main, 1),
            "net_5d": s(main, 5),
            "net_20d": s(main, 20),
            "super_large_5d": s(super_l, 5),
            "large_5d": s(large, 5),
            "mid_5d": s(mid, 5),
            "small_5d": s(small, 5),
            "net_pct_1d": round(float(main_pct.iloc[-1]), 2) if main_pct is not None and not pd.isna(main_pct.iloc[-1]) else None,
            "trend": [
                {"date": str(r["日期"])[:10],
                 "net": round(float(r["主力净流入-净额"]) / 1e8, 3) if not pd.isna(r["主力净流入-净额"]) else None}
                for _, r in df.tail(20).iterrows()
            ],
        }
        # 连续流入/流出
        streak = 0
        if main is not None:
            vals = [v for v in main.tail(10).tolist() if not pd.isna(v)]
            if vals:
                sign0 = 1 if vals[-1] > 0 else -1
                for v in reversed(vals):
                    if (v > 0) == (sign0 > 0) and v != 0:
                        streak += 1
                    else:
                        break
                out["streak_days"] = streak * sign0

        n5 = out.get("net_5d")
        sl5 = out.get("super_large_5d")
        sm5 = out.get("small_5d")
        if n5 is not None and sl5 is not None:
            if n5 > 0 and sl5 > 0:
                out["state"] = "主力净流入（超大单主导买入）"
            elif n5 < 0 and sl5 < 0:
                out["state"] = "主力净流出（超大单主导卖出）"
            elif n5 < 0 and sl5 > 0:
                out["state"] = "超大单在买、大单在卖，5日仍净流出（分歧）"
            else:
                out["state"] = "超大单在卖、大单在买，5日净流入（分歧）"
        elif n5 is not None:
            out["state"] = "主力净流入" if n5 > 0 else "主力净流出"

        # 散户接盘 / 对倒特征
        if sl5 is not None and sm5 is not None:
            if sl5 < 0 and sm5 > 0 and abs(sm5) > abs(sl5) * 0.6:
                out["retail_takeover"] = "超大单流出、小单流入 → 散户在接盘"
            elif sl5 > 0 and sm5 < 0:
                out["retail_takeover"] = "超大单流入、小单流出 → 散户在交筹码"
    except Exception as e:
        msg = str(e)
        if "RateLimit" in type(e).__name__ or "限流" in msg:
            msg = "东方财富资金流接口临时限流，稍后自动重试（缓存 60 秒）"
        out = {"available": False, "error": f"{msg[:120]}"}

    ttl = _MAIN_FUND_TTL if out.get("available") else 60
    _MAIN_FUND_CACHE[code] = (now, out, ttl)
    return out


def _lhb_table(period="近一月"):
    now = time.time()
    if _LHB_CACHE["tables"].get(period) and now - _LHB_CACHE["at"] < _LHB_TTL:
        return _LHB_CACHE["tables"][period]
    import akshare as ak
    df = ak.stock_lhb_stock_statistic_em(symbol=period)
    _LHB_CACHE["tables"][period] = df
    _LHB_CACHE["at"] = now
    return df


def lhb_info(code):
    """龙虎榜：该股近一月 / 近一年是否上榜、机构买卖、净买额"""
    code = str(code).zfill(6)
    out = {"available": False, "hit": False}
    try:
        got = {}
        for period, key in (("近一月", "m1"), ("近一年", "y1")):
            try:
                df = _lhb_table(period)
                if df is None or len(df) == 0:
                    continue
                row = df[df["代码"].astype(str).str.zfill(6) == code]
                if len(row):
                    r = row.iloc[0]
                    got[key] = {
                        "times": int(r["上榜次数"]) if not pd.isna(r["上榜次数"]) else None,
                        "last_date": str(r["最近上榜日"])[:10],
                        "net_buy_yi": round(float(r["龙虎榜净买额"]) / 1e8, 3) if not pd.isna(r["龙虎榜净买额"]) else None,
                        "buy_yi": round(float(r["龙虎榜买入额"]) / 1e8, 3) if not pd.isna(r["龙虎榜买入额"]) else None,
                        "sell_yi": round(float(r["龙虎榜卖出额"]) / 1e8, 3) if not pd.isna(r["龙虎榜卖出额"]) else None,
                        "inst_buy_times": int(r["买方机构次数"]) if not pd.isna(r["买方机构次数"]) else None,
                        "inst_sell_times": int(r["卖方机构次数"]) if not pd.isna(r["卖方机构次数"]) else None,
                        "inst_net_yi": round(float(r["机构买入净额"]) / 1e8, 3) if not pd.isna(r["机构买入净额"]) else None,
                    }
            except Exception:
                continue
        if got:
            out.update({"available": True, "hit": True, "periods": got,
                        "source": "东方财富龙虎榜统计"})
            m1 = got.get("m1") or {}
            if m1.get("net_buy_yi") is not None:
                out["verdict"] = ("近期上龙虎榜且净买入" if m1["net_buy_yi"] > 0
                                  else "近期上龙虎榜但净卖出")
        else:
            out.update({"available": True, "hit": False,
                        "note": "近一年未上龙虎榜（无主力资金异动记录）"})
    except Exception as e:
        out = {"available": False, "hit": False, "error": f"{type(e).__name__}: {str(e)[:100]}"}
    return out


def fund_flow(df, code=None, days=20):
    """资金面：主力资金（真实口径）+ 龙虎榜 + 量价辅助"""
    if df is None or len(df) < 25:
        return {"ok": False, "error": "数据不足"}
    d = df.copy()
    close = d["close"].astype(float)
    amt = d["amount"].astype(float) if "amount" in d.columns else None
    vol = d["volume"].astype(float)
    turn = d["turnover"].astype(float) if "turnover" in d.columns else None

    def avg(s, n):
        s = s.iloc[-n:]
        return float(s.mean()) if len(s) else None

    out = {"ok": True, "days": days}

    # ---- 1) 主力资金（真实数据）----
    out["main_fund"] = main_fund(code, days) if code else {"available": False, "error": "未提供代码"}
    # ---- 2) 龙虎榜 ----
    out["lhb"] = lhb_info(code) if code else {"available": False, "hit": False}

    # ---- 3) 量价辅助 ----
    out["amount_5d"] = round((avg(amt, 5) or 0) / 1e8, 2) if amt is not None else None
    out["amount_20d"] = round((avg(amt, 20) or 0) / 1e8, 2) if amt is not None else None

    # 价格与主力方向的背离检测（20 日）
    mf = out.get("main_fund") or {}
    if mf.get("available") and mf.get("net_20d") is not None and len(close) > 21:
        price_chg = float(close.iloc[-1] / close.iloc[-21] - 1) * 100
        out["price_20d"] = round(price_chg, 2)
        fund_up = mf["net_20d"] > 0
        price_up = price_chg > 0
        if fund_up != price_up:
            out["divergence"] = (
                "股价涨但主力在流出（警惕拉高出货）" if price_up else
                "股价跌但主力在流入（可能是吸筹）")
        else:
            out["divergence"] = "价格与主力资金同向，无背离"
    if out["amount_5d"] and out["amount_20d"]:
        out["volume_ratio_5v20"] = round(out["amount_5d"] / out["amount_20d"], 2)
        r = out["volume_ratio_5v20"]
        out["volume_state"] = "明显放量" if r > 1.5 else "温和放量" if r > 1.15 else \
                              "明显缩量" if r < 0.7 else "温和缩量" if r < 0.9 else "量能平稳"

    # 换手率（新浪 turnover 为小数，需 ×100）
    if turn is not None and turn.notna().any():
        t = turn.dropna()
        out["turnover_5d"] = round(float(t.iloc[-5:].mean()) * 100, 2) if len(t) >= 5 else None
        out["turnover_20d"] = round(float(t.iloc[-20:].mean()) * 100, 2) if len(t) >= 20 else None

    # 近 5/20 日涨跌
    out["chg_5d"] = round(float(close.iloc[-1] / close.iloc[-6] - 1) * 100, 2) if len(close) > 6 else None
    out["chg_20d"] = round(float(close.iloc[-1] / close.iloc[-21] - 1) * 100, 2) if len(close) > 21 else None

    # 量价配合（每日 |涨跌| 与量能变化的关系）
    ret = close.pct_change()
    vr = vol / vol.rolling(20).mean()
    up_vol = float(vr[ret > 0].iloc[-20:].mean()) if len(ret) > 20 else None
    dn_vol = float(vr[ret < 0].iloc[-20:].mean()) if len(ret) > 20 else None
    out["up_day_volume_ratio"] = round(up_vol, 2) if up_vol == up_vol and up_vol else None
    out["down_day_volume_ratio"] = round(dn_vol, 2) if dn_vol == dn_vol and dn_vol else None
    if out["up_day_volume_ratio"] and out["down_day_volume_ratio"]:
        out["volume_price_note"] = (
            "涨时放量、跌时缩量（资金偏流入特征）"
            if out["up_day_volume_ratio"] > out["down_day_volume_ratio"] else
            "涨时缩量、跌时放量（资金偏流出特征）")

    # 连续涨跌天数
    sign = np.sign(ret.dropna().values) if len(ret.dropna()) else np.array([])
    streak = 0
    if len(sign):
        last = sign[-1]
        for s in sign[::-1]:
            if s == last and s != 0:
                streak += 1
            else:
                break
    out["streak"] = int(streak) * (1 if (len(sign) and sign[-1] > 0) else -1 if len(sign) else 0)

    # 振幅
    if "high" in d.columns and "low" in d.columns:
        amp = ((d["high"] - d["low"]) / close * 100).iloc[-20:]
        out["amplitude_20d_avg"] = round(float(amp.mean()), 2)

    out["note"] = ("主力资金为东方财富资金流口径（超大单+大单），与龙虎榜互为印证；"
                   "量价部分由日线自算，仅作辅助")
    out["northbound"] = None
    return out
