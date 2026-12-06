# -*- coding: utf-8 -*-
"""
capital.py —— 资金面（北向 / 两融 / 大宗交易）
================================================================
三个视角看「钱在往哪走」：
    北向资金   外资买还是卖（情绪 + 风向）
    两融余额   杠杆资金多少（暴增 = 情绪过热，反向指标）
    大宗交易   机构出货还是进货（折价率是信号）

⚠ 数据源说明：
    北向、大宗只有东财有；但都是**低频数据**（一天一次），
    缓存 6~12 小时，不会像行情那样撞限流。
    两融走上交所官方 + 东财账户统计（深交所接口不稳，跳过）。
"""

import time
import threading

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


def _num(v, d=0.0, nd=2):
    try:
        f = float(v)
        if pd.isna(f):
            return d
        return round(f, nd)
    except Exception:
        return d


def _opt_num(v, nd=2):
    """可能是 NaN 的数值，返回 None 而不是 0"""
    try:
        f = float(v)
        if pd.isna(f):
            return None
        return round(f, nd)
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
#  ① 北向资金
# ══════════════════════════════════════════════════════════════
def northbound(ttl: int = 21600) -> dict:
    """北向资金：今日流向 + 近 20 日趋势"""

    def fetch():
        import akshare as ak
        out = {"ok": True}

        # 今日汇总
        try:
            df = ak.stock_hsgt_fund_flow_summary_em()
            rows = []
            for _, r in df.iterrows():
                rows.append({
                    "board": str(r.get("板块") or ""),
                    "direction": str(r.get("资金方向") or ""),
                    "net_buy": _opt_num(r.get("成交净买额")),
                    "net_in": _opt_num(r.get("资金净流入")),
                    "up": _opt_num(r.get("上涨数"), 0),
                    "down": _opt_num(r.get("下跌数"), 0),
                })
            out["today"] = rows
            out["date"] = str(df.iloc[0].get("交易日") or "")[:10] if len(df) else ""
        except Exception as e:
            out["today_error"] = str(e)[:80]

        # 历史趋势（找最后一个有效值，因为最新几天可能是 NaN）
        try:
            h = ak.stock_hsgt_hist_em(symbol="北向资金")
            h = h.tail(60)
            series = []
            for _, r in h.iterrows():
                v = _opt_num(r.get("当日成交净买额"))
                series.append({"date": str(r.get("日期") or "")[:10], "net": v})
            # 最近 5 日累计（跳过 NaN）
            vals = [x["net"] for x in series if x["net"] is not None][-5:]
            out["recent5_sum"] = round(sum(vals), 2) if vals else None
            out["series"] = series[-20:]
            out["valid_days"] = len(vals)
        except Exception as e:
            out["hist_error"] = str(e)[:80]

        # 结论
        s5 = out.get("recent5_sum")
        if s5 is None or s5 == 0:
            out["verdict"] = ("北向资金 2024 年 8 月起取消逐日披露（证监会新规改季度公布），"
                               "所以看不到每日净买入了。这块只能用两融和大宗补")
            out["deprecated"] = True
        elif s5 > 100:
            out["verdict"] = f"近 5 日北向净买入 {s5:.0f} 亿 —— 外资在买，偏积极"
        elif s5 > 0:
            out["verdict"] = f"近 5 日北向净买入 {s5:.0f} 亿 —— 小幅流入"
        elif s5 > -100:
            out["verdict"] = f"近 5 日北向净卖出 {abs(s5):.0f} 亿 —— 小幅流出"
        else:
            out["verdict"] = f"近 5 日北向净卖出 {abs(s5):.0f} 亿 —— 外资在撤，注意"
        return out

    return _cached("northbound", ttl, fetch)


def northbound_stock(code: str, ttl: int = 43200) -> dict:
    """单只票的北向持股（数据可能滞后，接口更新不勤）"""
    code = str(code).zfill(6)

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_hsgt_individual_em(symbol=code)
        except Exception as e:
            return {"ok": False, "error": f"北向持股接口失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": "这只票没有北向持股记录"}

        last = df.iloc[-1]
        shares = _opt_num(last.get("持股数量"), 0)
        value = _opt_num(last.get("持股市值"), 0)
        pct = _opt_num(last.get("持股数量占A股百分比"))
        date = str(last.get("持股日期") or "")[:10]

        return {
            "ok": True, "available": True,
            "date": date,
            "shares": shares,
            "value_yi": round(value / 1e8, 2) if value else None,
            "pct": pct,
            "note": (f"截至 {date} 北向持股 {shares:,.0f} 股"
                     f"（占流通 {pct}%），市值 {value/1e8:.2f} 亿"
                     if shares else "无持股"),
            "stale": date < time.strftime("%Y-%m-%d", time.localtime(time.time() - 90 * 86400)),
        }

    return _cached(f"nbs_{code}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ② 融资融券
# ══════════════════════════════════════════════════════════════
def margin(ttl: int = 21600) -> dict:
    """两融余额：上交所 + 全市场账户统计"""

    def fetch():
        import akshare as ak
        out = {"ok": True}

        # 上交所（数据最稳）
        try:
            df = ak.stock_margin_sse(start_date="20260801", end_date="20261231")
            if df is not None and len(df):
                df = df.tail(30)
                last = df.iloc[-1]
                out["sse"] = {
                    "date": str(last.get("信用交易日期") or "")[:8],
                    "balance_yi": round(_num(last.get("融资融券余额")) / 1e8, 1),
                    "fin_balance_yi": round(_num(last.get("融资余额")) / 1e8, 1),
                    "short_balance_yi": round(_num(last.get("融券余量金额")) / 1e8, 1),
                }
                # 趋势：首尾对比
                first = df.iloc[0]
                b0 = _num(first.get("融资融券余额")) / 1e8
                b1 = out["sse"]["balance_yi"]
                if b0:
                    out["sse"]["chg_pct"] = round((b1 / b0 - 1) * 100, 2)
        except Exception as e:
            out["sse_error"] = str(e)[:70]

        # 全市场账户统计
        try:
            a = ak.stock_margin_account_info()
            if a is not None and len(a):
                a = a.tail(30)
                last = a.iloc[-1]
                out["all"] = {
                    "date": str(last.get("日期") or "")[:10],
                    "fin_balance_yi": _opt_num(last.get("融资余额")),
                    "short_balance_yi": _opt_num(last.get("融券余额")),
                    "fin_buy_yi": _opt_num(last.get("融资买入额")),
                    "investors_wan": _opt_num(last.get("个人投资者数量")),
                }
                first = a.iloc[0]
                f0 = _opt_num(first.get("融资余额"))
                f1 = out["all"]["fin_balance_yi"]
                if f0 and f1:
                    out["all"]["chg_pct_30d"] = round((f1 / f0 - 1) * 100, 2)
        except Exception as e:
            out["all_error"] = str(e)[:70]

        # 结论：两融暴增 = 情绪过热（反向指标）
        chg = (out.get("all") or {}).get("chg_pct_30d")
        if chg is None:
            out["verdict"] = "两融趋势数据不足"
        elif chg > 15:
            out["verdict"] = (f"两融余额 30 天增了 {chg}% —— 杠杆资金在猛加，"
                              f"这是情绪过热的典型信号，通常不是好事")
        elif chg > 5:
            out["verdict"] = f"两融余额 30 天增 {chg}% —— 杠杆小幅加仓，情绪偏热"
        elif chg > -5:
            out["verdict"] = f"两融余额 30 天变动 {chg:+.1f}% —— 杠杆资金基本稳定"
        else:
            out["verdict"] = f"两融余额 30 天减 {abs(chg)}% —— 杠杆在撤，情绪转冷"
        return out

    return _cached("margin", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ③ 大宗交易
# ══════════════════════════════════════════════════════════════
def block_trade(code: str = None, days: int = 30, ttl: int = 21600) -> dict:
    """大宗交易：折价率高 = 机构急着出货"""
    code_in = str(code).zfill(6) if code else None

    def fetch():
        import akshare as ak
        import datetime as dt

        end = dt.date.today()
        start = end - dt.timedelta(days=days)
        try:
            df = ak.stock_dzjy_mrmx(
                symbol="A股",
                start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"))
        except Exception as e:
            return {"ok": False, "error": f"大宗交易接口失败：{str(e)[:70]}"}
        if df is None or len(df) == 0:
            return {"ok": True, "available": False, "note": f"近 {days} 天没有大宗交易"}

        df["证券代码"] = df["证券代码"].astype(str).str.zfill(6)

        if code_in:
            df = df[df["证券代码"] == code_in]
            if len(df) == 0:
                return {"ok": True, "available": False,
                        "note": f"{code_in} 近 {days} 天没有大宗交易"}

        rows = []
        for _, r in df.head(60).iterrows():
            disc = _opt_num(r.get("折溢率"))     # 负数=折价
            rows.append({
                "date": str(r.get("交易日期") or "")[:10],
                "code": str(r.get("证券代码") or ""),
                "name": str(r.get("证券简称") or ""),
                "price": _opt_num(r.get("成交价")),
                "close": _opt_num(r.get("收盘价")),
                "discount": disc,
                "volume": _opt_num(r.get("成交量"), 0),
                "amount_yi": round((_opt_num(r.get("成交额"), 0) or 0) / 1e8, 3),
            })

        # 关键：折价率超过 -10% 的，通常是急着出货
        heavy = [x for x in rows if x["discount"] is not None and x["discount"] <= -10]
        prem = [x for x in rows if x["discount"] is not None and x["discount"] >= 3]

        out = {
            "ok": True, "available": True, "count": len(rows), "items": rows,
            "heavy_discount": heavy[:10],
            "premium": prem[:10],
        }
        if code_in:
            if heavy:
                out["verdict"] = (f"近 {days} 天有 {len(heavy)} 笔折价超 10% 的大宗交易 ——"
                                  f"有人急着出手，警惕")
            elif prem:
                out["verdict"] = f"近 {days} 天有 {len(prem)} 笔溢价成交 —— 有人愿意高价接，偏积极"
            else:
                out["verdict"] = f"近 {days} 天 {len(rows)} 笔大宗，折溢价正常"
        else:
            out["verdict"] = (f"全市场近 {days} 天 {len(rows)} 笔大宗交易，"
                              f"其中 {len(heavy)} 笔折价超 10%")
        return out

    return _cached(f"dzjy_{code_in}_{days}", ttl, fetch)


def summary(code: str = None) -> dict:
    """资金面汇总"""
    return {
        "ok": True,
        "northbound": northbound(),
        "margin": margin(),
        "block_trade": block_trade(code=code),
    }
