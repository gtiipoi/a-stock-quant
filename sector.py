# -*- coding: utf-8 -*-
"""
sector.py —— 行业/板块联动
================================================================
解决的问题：只看一只票是盲的。个股跌但板块涨 = 个股有问题；
            个股涨但板块跌 = 独苗，风险大。

数据源（**刻意避开东财 push2**）：
    板块排行    同花顺 stock_board_industry_summary_ths   90 个行业
    板块成分    新浪   stock_sector_detail              按板块查成分股
    板块走势    同花顺 stock_board_industry_index_ths     单板块指数 K 线

个股属于哪个板块：接口没有直接反查，用「遍历板块成分股 + 缓存」实现。
    新浪只有 49 个板块，遍历一次约 49 次请求，但缓存一天，只算一次。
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


# ══════════════════════════════════════════════════════════════
#  ① 板块排行（同花顺行业一览）
# ══════════════════════════════════════════════════════════════
def board_rank(ttl: int = 900) -> dict:
    """今日行业板块涨跌排行"""

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_board_industry_summary_ths()
        except Exception as e:
            return {"ok": False, "error": f"同花顺板块接口失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": False, "error": "同花顺返回空"}

        rename = {
            "板块": "name", "涨跌幅": "pct", "总成交量": "volume",
            "总成交额": "amount", "净流入": "net_in", "上涨家数": "up",
            "下跌家数": "down", "均价": "avg_price",
            "领涨股": "leader", "领涨股-最新价": "leader_price",
            "领涨股-涨跌幅": "leader_pct",
        }
        df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

        rows = []
        for _, r in df.iterrows():
            rows.append({
                "name": str(r.get("name") or ""),
                "pct": _num(r.get("pct")),
                "net_in": _num(r.get("net_in")),
                "amount": _num(r.get("amount")),
                "up": int(_num(r.get("up"))),
                "down": int(_num(r.get("down"))),
                "leader": str(r.get("leader") or ""),
                "leader_pct": _num(r.get("leader_pct")),
            })

        rows.sort(key=lambda x: -x["pct"])
        up_boards = sum(1 for x in rows if x["pct"] > 0)
        return {
            "ok": True,
            "count": len(rows),
            "up_boards": up_boards,
            "down_boards": len(rows) - up_boards,
            "top": rows[:15],
            "bottom": rows[-15:][::-1],
            "all": rows,
            "summary": f"{up_boards} 个板块上涨，{len(rows)-up_boards} 个下跌",
        }

    return _cached("board_rank", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ② 板块成分股（新浪，非东财）
# ══════════════════════════════════════════════════════════════
def sector_list(ttl: int = 3600) -> dict:
    """新浪板块列表（带 label，查成分股要用）"""

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_sector_spot(indicator="新浪行业")
        except Exception as e:
            return {"ok": False, "error": f"新浪板块失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": False, "error": "新浪返回空"}

        rows = []
        for _, r in df.iterrows():
            rows.append({
                "label": str(r.get("label") or ""),
                "name": str(r.get("板块") or ""),
                "pct": _num(r.get("涨跌幅")),
                "count": int(_num(r.get("公司家数"))),
                "amount": _num(r.get("总成交额"), nd=0),
            })
        rows.sort(key=lambda x: -x["pct"])
        return {"ok": True, "count": len(rows), "items": rows}

    return _cached("sector_list", ttl, fetch)


def sector_stocks(label: str, ttl: int = 3600) -> dict:
    """某个新浪板块的成分股"""

    def fetch():
        import akshare as ak
        try:
            df = ak.stock_sector_detail(sector=label)
        except Exception as e:
            return {"ok": False, "error": f"板块成分失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": False, "error": "该板块没有成分股数据"}

        # 只重命名需要的列（code/name 本来就是对的，不能重复映射）
        col_map = {"trade": "price", "changepercent": "pct",
                   "amount": "amount", "mktcap": "mktcap",
                   "turnoverratio": "turnover"}
        df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})

        rows = []
        for _, r in df.iterrows():
            code = str(r.get("code") or "").strip()
            if not code:
                continue
            # 新浪 code 可能带 sh/sz 前缀
            if code[:2] in ("sh", "sz"):
                code = code[2:]
            rows.append({
                "code": code.zfill(6),
                "name": str(r.get("name") or ""),
                "price": _num(r.get("price")),
                "pct": _num(r.get("pct")),
            })
        rows.sort(key=lambda x: -(x.get("pct") or 0))
        return {"ok": True, "label": label, "count": len(rows), "items": rows}

    return _cached(f"sector_stocks_{label}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ③ 个股属于哪个板块（遍历反查 + 缓存）
# ══════════════════════════════════════════════════════════════
def stock_sector(code: str, ttl: int = 86400) -> dict:
    """反查个股所属的新浪行业板块（缓存一天，只算一次）"""
    code = str(code).zfill(6)

    def fetch():
        sl = sector_list()
        if not sl.get("ok"):
            return {"ok": False, "error": "板块列表不可用"}

        hit = []
        for s in sl["items"]:
            d = sector_stocks(s["label"])
            if not d.get("ok"):
                continue
            for x in d["items"]:
                if x["code"] == code:
                    hit.append({
                        "label": s["label"], "name": s["name"],
                        "pct": s["pct"], "stock_pct": x["pct"],
                        "price": x["price"],
                    })
                    break

        if not hit:
            return {"ok": True, "found": False,
                    "note": "没在新浪行业板块里找到这只票（可能属于概念板块或新股）"}

        # 用板块涨跌幅和个股涨跌幅对比
        main = hit[0]
        diff = round((main.get("stock_pct") or 0) - (main.get("pct") or 0), 2)
        bp = main.get("pct") or 0
        if diff <= -2:
            if bp > 0:
                verdict = f"个股跑输板块 {abs(diff)} 个百分点 —— 板块在涨它在跌，个股自身有问题"
            else:
                verdict = (f"个股跑输板块 {abs(diff)} 个百分点 —— "
                           f"板块已经跌 {abs(bp):.2f}%，它跌得更狠，比板块还弱")
        elif diff >= 2:
            if bp < 0:
                verdict = (f"个股跑赢板块 {diff} 个百分点 —— "
                           f"板块跌 {abs(bp):.2f}% 它还能扛住，是板块里的抗跌股")
            else:
                verdict = f"个股跑赢板块 {diff} 个百分点 —— 强于板块，是板块里的强势股"
        else:
            verdict = f"与板块基本同步（差 {diff} 个百分点）"

        return {
            "ok": True, "found": True, "code": code,
            "sectors": hit,
            "main": main,
            "diff": diff,
            "verdict": verdict,
        }

    return _cached(f"stock_sector_{code}", ttl, fetch)


# ══════════════════════════════════════════════════════════════
#  ④ 板块指数走势（同花顺）
# ══════════════════════════════════════════════════════════════
def board_index(name: str, days: int = 120, ttl: int = 1800) -> dict:
    """某个行业的指数 K 线"""
    import datetime as dt

    def fetch():
        import akshare as ak
        end = dt.date.today()
        start = end - dt.timedelta(days=days * 2)
        try:
            df = ak.stock_board_industry_index_ths(
                symbol=name,
                start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"))
        except Exception as e:
            return {"ok": False, "error": f"板块指数失败：{str(e)[:80]}"}
        if df is None or len(df) == 0:
            return {"ok": False, "error": f"板块「{name}」没有指数数据"}

        df = df.tail(days)
        dates = [str(x)[:10] for x in df.iloc[:, 0]]
        closes = [_num(x) for x in df.iloc[:, 2]] if df.shape[1] > 2 else []
        return {"ok": True, "name": name, "dates": dates, "closes": closes,
                "count": len(df)}

    return _cached(f"board_index_{name}_{days}", ttl, fetch)


def context(code: str) -> dict:
    """给单只票的「板块联动」汇总"""
    ss = stock_sector(code)
    br = board_rank()

    out = {"ok": True, "code": code, "sector": ss}
    if br.get("ok"):
        out["market"] = {
            "summary": br["summary"],
            "top3": [f"{x['name']} {x['pct']:+.2f}%" for x in br["top"][:3]],
            "bottom3": [f"{x['name']} {x['pct']:+.2f}%" for x in br["bottom"][:3]],
        }
        # 找该板块在排行里第几
        if ss.get("found"):
            nm = ss["main"]["name"]
            for i, x in enumerate(br["all"]):
                if x["name"] == nm:
                    out["rank"] = {"pos": i + 1, "total": br["count"], "pct": x["pct"]}
                    break
    return out
