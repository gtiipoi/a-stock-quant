# -*- coding: utf-8 -*-
"""
market.py —— 市场级数据
================================================================
职责：全市场实时快照 / 条件筛选 / 分钟线 / 日内回测 / 波动区间 / 历史同形态统计
不负责：单股日线与指标(quant.py)、公司资料与财报(fundamental.py)、HTTP 路由(webapp.py)
常量都在 config.py。

为什么自己写新浪批量行情：
    东财 push2（stock_zh_a_spot_em）长期限流，全市场快照拿不到。
    新浪 hq.sinajs.cn 支持一次 150 只，5200 只全市场约 6 秒，稳定不限流。
"""
import os
import time
import datetime as dt

import numpy as np
import pandas as pd
import requests

import config

BASE_DIR = config.BASE_DIR
CACHE_DIR = config.CACHE_DIR
SINA_URL = config.SINA_BATCH_URL
SINA_HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
}


def _prefix(code):
    c = str(code).strip().lower()
    if c[:2] in ("sh", "sz", "bj"):
        return c
    c = c.zfill(6)
    if c.startswith("6"):
        return "sh" + c
    if c.startswith(("0", "3")):
        return "sz" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sh" + c


# ---------------- 新浪批量行情 ----------------
def sina_batch_quotes(codes, chunk=config.SINA_BATCH_CHUNK,
                      workers=config.SINA_BATCH_WORKERS, timeout=config.SINA_BATCH_TIMEOUT):
    """批量拉实时行情。返回 [{code,name,price,prev,pct,open,high,low,volume,amount,date,time}]"""
    codes = [str(c).strip() for c in codes if str(c).strip()]
    if not codes:
        return []
    groups = [codes[i:i + chunk] for i in range(0, len(codes), chunk)]

    def fetch(group):
        url = SINA_URL + ",".join(_prefix(c) for c in group)
        try:
            r = requests.get(url, headers=SINA_HEADERS, timeout=timeout)
            r.encoding = "gbk"
        except Exception:
            return []
        rows = []
        for line in r.text.split("\n"):
            if '="' not in line:
                continue
            try:
                sym = line.split("hq_str_")[1].split("=")[0]
                body = line.split('="')[1].rstrip('";').rstrip('"')
            except Exception:
                continue
            f = body.split(",")
            if len(f) < 32 or not f[0]:
                continue
            try:
                price = float(f[3])
                prev = float(f[2])
            except Exception:
                continue
            rows.append({
                "code": sym[2:],
                "name": f[0].replace(" ", ""),
                "open": float(f[1] or 0),
                "prev": prev,
                "price": price,
                "high": float(f[4] or 0),
                "low": float(f[5] or 0),
                "volume": float(f[8] or 0),
                "amount": float(f[9] or 0),
                "date": f[30],
                "time": f[31],
            })
        return rows

    out = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for part in ex.map(fetch, groups):
            out.extend(part)

    for r in out:
        p, prev = r["price"], r["prev"]
        r["pct"] = round((p / prev - 1) * 100, 2) if prev > 0 and p > 0 else None
        r["amplitude"] = round((r["high"] - r["low"]) / prev * 100, 2) if prev > 0 else None
        r["amount_yi"] = round(r["amount"] / 1e8, 2)  # 成交额(亿)
    return out


# ---------------- 全市场快照 ----------------
_SNAP = {"at": 0, "data": None}


def _universe():
    """全市场代码表（复用 quant 的名称库）"""
    from quant import _load_name_cache
    return list(_load_name_cache().keys())


def market_snapshot(force=False, ttl=config.SNAPSHOT_TTL):
    """全市场实时快照（缓存 ttl 秒）"""
    if not force and _SNAP["data"] and time.time() - _SNAP["at"] < ttl:
        return _SNAP["data"], _SNAP["at"]
    codes = _universe()
    rows = sina_batch_quotes(codes)
    # 去掉退市/停牌（价格或昨收为 0）
    rows = [r for r in rows if r["price"] > 0 and r["prev"] > 0]
    _SNAP["data"] = rows
    _SNAP["at"] = time.time()
    return rows, _SNAP["at"]


def screen(conds):
    """按实时行情初筛全市场。
    conds: pct_min/pct_max/price_min/price_max/amount_min(亿)/amplitude_min/sort_by/limit/keyword
    """
    rows, at = market_snapshot()
    pct_min = conds.get("pct_min")
    pct_max = conds.get("pct_max")
    price_min = conds.get("price_min")
    price_max = conds.get("price_max")
    amount_min = conds.get("amount_min")     # 亿元
    amp_min = conds.get("amplitude_min")
    kw = (conds.get("keyword") or "").strip()

    out = []
    for r in rows:
        p = r.get("pct")
        if p is None:
            continue
        if pct_min is not None and p < pct_min:
            continue
        if pct_max is not None and p > pct_max:
            continue
        if price_min is not None and r["price"] < price_min:
            continue
        if price_max is not None and r["price"] > price_max:
            continue
        if amount_min is not None and r["amount_yi"] < amount_min:
            continue
        if amp_min is not None and (r.get("amplitude") or 0) < amp_min:
            continue
        if kw and kw not in r["name"] and kw not in r["code"]:
            continue
        out.append(r)

    sort_by = conds.get("sort_by") or "pct"
    reverse = conds.get("sort_desc", True)
    key_map = {"pct": "pct", "amount": "amount_yi", "price": "price", "amplitude": "amplitude", "volume": "volume"}
    k = key_map.get(sort_by, "pct")
    out.sort(key=lambda x: (x.get(k) is None, -(x.get(k) or 0) if reverse else (x.get(k) or 0)))

    limit = int(conds.get("limit") or 100)
    return {
        "total_matched": len(out),
        "universe": len(rows),
        "as_of": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)),
        "rows": out[:limit],
    }


# ---------------- 分钟线 ----------------
def load_minute(code, period="5"):
    """分钟线。period: 1/5/15/30/60"""
    import akshare as ak
    sym = _prefix(code)
    period = str(period)
    df = None
    errors = []
    for adj in (("qfq", "") if period != "1" else ("", "qfq")):
        try:
            df = ak.stock_zh_a_hist_min_sina(symbol=sym, period=period, adjust=adj)
            if df is not None and len(df):
                break
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
    if df is None or len(df) == 0:
        raise RuntimeError("分钟线拉取失败: " + " | ".join(errors[-2:]))

    df = df.rename(columns={"day": "date"})
    for c in ("open", "close", "high", "low", "volume"):
        df[c] = df[c].astype(float)
    if "amount" in df.columns:
        df["amount"] = df["amount"].astype(float)
    else:
        df["amount"] = np.nan
    df["date"] = df["date"].astype(str)
    df = df.sort_values("date").reset_index(drop=True)
    return df


def intraday_backtest(df_min, mode="ma", fee_rate=config.DEFAULT_FEE,
                      stamp_rate=config.DEFAULT_STAMP,
                      slippage=config.INTRADAY_SLIP,
                      init_cash=config.INTRADAY_CASH):
    """日内策略回测（不留隔夜仓）
    mode:
      ma  —— 当日首次 MA5 上穿 MA20 买入，死叉卖出，收盘前未死叉则平仓
      orb —— 开盘 30 分钟区间突破：上破区间高点买入，跌破区间低点或收盘卖出
    注意：A股 T+1，此回测是「日内择时能力」评估，不是真实可执行的 T+0。
    """
    if df_min is None or len(df_min) < 60:
        return None
    df = df_min.copy()
    df["ma5"] = df["close"].rolling(5).mean()
    df["ma20"] = df["close"].rolling(20).mean()
    df["day"] = df["date"].str.slice(0, 10)

    cash = float(init_cash)
    trades = []
    no_cash = 0

    for d, g in df.groupby("day", sort=True):
        g = g.reset_index(drop=True)
        if len(g) < 25:
            continue
        buy_i = sell_i = None

        if mode == "orb":
            # 前 6 根（30 分钟）定区间
            hi = float(g.loc[:5, "high"].max())
            lo = float(g.loc[:5, "low"].min())
            for i in range(6, len(g)):
                if buy_i is None and float(g.loc[i, "high"]) > hi:
                    buy_i = i
                elif buy_i is not None and float(g.loc[i, "low"]) < lo:
                    sell_i = i
                    break
        else:
            for i in range(20, len(g)):
                a1, b1 = g.loc[i - 1, "ma5"], g.loc[i - 1, "ma20"]
                a2, b2 = g.loc[i, "ma5"], g.loc[i, "ma20"]
                if np.isnan(a1) or np.isnan(b1) or np.isnan(a2) or np.isnan(b2):
                    continue
                if buy_i is None and a1 <= b1 and a2 > b2:
                    buy_i = i
                elif buy_i is not None and a1 >= b1 and a2 < b2:
                    sell_i = i
                    break

        if buy_i is None:
            continue
        buy_px = float(g.loc[buy_i, "close"]) * (1 + slippage)
        qty = int(cash / (buy_px * (1 + fee_rate)) / 100) * 100
        if qty <= 0:
            no_cash += 1
            continue
        sell_i = sell_i if sell_i is not None else len(g) - 1
        sell_px = float(g.loc[sell_i, "close"]) * (1 - slippage)
        buy_gross = qty * buy_px
        buy_fee = max(buy_gross * fee_rate, 5.0)
        sell_gross = qty * sell_px
        sell_fee = max(sell_gross * fee_rate, 5.0) + sell_gross * stamp_rate
        pnl = sell_gross - sell_fee - buy_gross - buy_fee
        cash += pnl
        net_pct = pnl / buy_gross * 100 if buy_gross else 0.0
        trades.append({
            "date": d,
            "buy_time": str(g.loc[buy_i, "date"])[11:16],
            "sell_time": str(g.loc[sell_i, "date"])[11:16],
            "buy": round(buy_px, 2), "sell": round(sell_px, 2),
            "shares": qty, "pnl": round(pnl, 2),
            "gross_pct": round(sell_px / buy_px * 100 - 100, 2),  # 毛涨跌（不含费）
            "net_pct": round(net_pct, 2),                          # 净收益（含佣金+印花税）
            "fee": round(buy_fee + sell_fee, 2),
        })

    base = {"mode": mode, "init_cash": init_cash, "no_cash_skips": no_cash,
            "trading_days": int(df["day"].nunique())}
    if not trades:
        base.update({"days": 0, "trades": [], "ret": 0.0, "win_rate": None,
                     "avg_pnl_pct": None,
                     "note": "资金不足一手" if no_cash else "区间内未触发该策略信号"})
        return base

    wins = len([t for t in trades if t["pnl"] > 0])
    total_ret = (cash / init_cash - 1) * 100
    base.update({
        "days": len(trades),
        "trades": trades[-40:],
        "ret": round(total_ret, 2),
        "win_rate": round(wins / len(trades) * 100, 1),
        "avg_net_pct": round(float(np.mean([t["net_pct"] for t in trades])), 2),
        "avg_gross_pct": round(float(np.mean([t["gross_pct"] for t in trades])), 2),
        "avg_fee_pct": round(float(np.mean([t["fee"] / (t["buy"] * t["shares"]) * 100
                                           for t in trades])), 2),
        "best": max(trades, key=lambda t: t["net_pct"]),
        "worst": min(trades, key=lambda t: t["net_pct"]),
        "range": f"{trades[0]['date']} ~ {trades[-1]['date']}",
        "note": "",
    })
    return base


# ---------------- 波动区间（替代线性外推） ----------------
def volatility_bands(df, days=20):
    """基于历史波动率的未来价格区间（对数正态近似，不假设趋势方向）"""
    c = df["close"].astype(float)
    rets = np.log(c / c.shift(1)).dropna()
    if len(rets) < 30:
        return None
    cur = float(c.iloc[-1])

    def band(n_days):
        window = rets.iloc[-n_days * 2:] if len(rets) > n_days * 2 else rets
        sd_d = float(window.std())
        sd_n = sd_d * (days ** 0.5)
        return {
            "sigma_daily": round(sd_d * 100, 2),
            "sigma_period": round(sd_n * 100, 2),
            "up1": round(cur * float(np.exp(sd_n)), 2),
            "dn1": round(cur * float(np.exp(-sd_n)), 2),
            "up2": round(cur * float(np.exp(2 * sd_n)), 2),
            "dn2": round(cur * float(np.exp(-2 * sd_n)), 2),
            "window": n_days,
        }

    b20 = band(20)
    b60 = band(60)
    atr = float(df["atr"].iloc[-1]) if "atr" in df.columns and not np.isnan(df["atr"].iloc[-1]) else None
    high20 = float(df["high"].iloc[-20:].max())
    low20 = float(df["low"].iloc[-20:].min())
    return {
        "days": days,
        "current": round(cur, 2),
        "vol20": b20,
        "vol60": b60,
        "atr": round(atr, 2) if atr else None,
        "stop_suggest": round(cur - 1.5 * atr, 2) if atr else None,
        "range20": [round(low20, 2), round(high20, 2)],
        "note": "区间由历史波动率推导，约 68% 概率落在 1σ 内、95% 落在 2σ 内；不含方向判断",
    }


# ---------------- 历史同形态统计 ----------------
def pattern_stats(df, horizons=(3, 5, 10)):
    """当前技术形态在历史上的胜率统计（不预测，只给样本统计）"""
    d = df.copy()
    need = ["ma5", "ma20", "dif", "dea", "rsi", "boll_mid"]
    if any(c not in d.columns for c in need):
        return None

    feat = pd.DataFrame({
        "ma": (d["ma5"] > d["ma20"]).astype(int),
        "macd": (d["dif"] > d["dea"]).astype(int),
        "rsi_zone": np.where(d["rsi"] < 30, 0, np.where(d["rsi"] < 50, 1, np.where(d["rsi"] < 70, 2, 3))),
        "boll": (d["close"] > d["boll_mid"]).astype(int),
        "up": (d["close"] > d["close"].shift(1)).astype(int),
    }, index=d.index)

    cur = feat.iloc[-1]
    mask = (
        (feat["ma"] == cur["ma"]) &
        (feat["macd"] == cur["macd"]) &
        (feat["rsi_zone"] == cur["rsi_zone"]) &
        (feat["boll"] == cur["boll"])
    )
    label = {
        "均线": "多头排列" if cur["ma"] else "空头排列",
        "MACD": "金叉" if cur["macd"] else "死叉",
        "RSI": ["超卖(<30)", "偏弱(30-50)", "偏强(50-70)", "超买(>70)"][int(cur["rsi_zone"])],
        "布林": "中轨上方" if cur["boll"] else "中轨下方",
    }

    out = []
    for h in horizons:
        fwd = d["close"].shift(-h) / d["close"] - 1
        sample = fwd[mask].dropna()
        if len(sample) < 5:
            out.append({"horizon": h, "samples": len(sample), "win_rate": None,
                        "avg": None, "median": None, "best": None, "worst": None,
                        "note": "历史样本不足，统计不可靠"})
            continue
        out.append({
            "horizon": h,
            "samples": int(len(sample)),
            "win_rate": round(float((sample > 0).mean() * 100), 1),
            "avg": round(float(sample.mean() * 100), 2),
            "median": round(float(sample.median() * 100), 2),
            "best": round(float(sample.max() * 100), 2),
            "worst": round(float(sample.min() * 100), 2),
            "note": "",
        })

    base = d["pct"].dropna() if "pct" in d.columns else (d["close"].pct_change().dropna() * 100)
    out_base = []
    for h in horizons:
        fwd = d["close"].shift(-h) / d["close"] - 1
        s = fwd.dropna()
        out_base.append({
            "horizon": h,
            "win_rate": round(float((s > 0).mean() * 100), 1) if len(s) else None,
            "avg": round(float(s.mean() * 100), 2) if len(s) else None,
        })

    return {
        "pattern": label,
        "match_count": int(mask.sum()),
        "total_days": int(len(d)),
        "stats": out,
        "baseline": out_base,
        "note": "「同形态」= 均线方向 + MACD 状态 + RSI 分区 + 布林中轨位置全部相同；基准=该股全部交易日",
    }


# ---------------- 分红/股本等辅助 ----------------
def price_limits(code):
    """涨跌停价（主板10%、创业板/科创板20%、ST 5% 无法判断，按板块给）"""
    c = str(code).zfill(6)
    if c.startswith("688"):
        pct = 0.20
    elif c.startswith("30"):
        pct = 0.20
    elif c.startswith(("4", "8")):
        pct = 0.30
    else:
        pct = 0.10
    return {"limit_pct": pct * 100}
