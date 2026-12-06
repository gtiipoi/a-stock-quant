# -*- coding: utf-8 -*-
"""
xueqiu.py —— 雪球数据（需要登录 cookie）
================================================================
有了完整 cookie 后，雪球这几个接口能用了：
    批量报价    比东财稳，比腾讯慢一点，作为第 5 层备选
    日 K 线     字段全（含换手率、成交额、MA5/10/20/30）
    自选股      把你的雪球自选同步进来
    热门股      雪球热度榜（情绪面）

cookie 存 xueqiu_cookie.json，一般 1 个月有效（看 xq_id_token 的 exp）。

⚠ 判断成功的正确方式：
    雪球返回 200 时 error_code 字段也可能存在，值为 0 或 null，
    不能只看"有没有 error_code"，要看它的值。
"""

import json
import time
from pathlib import Path

import pandas as pd
import requests

COOKIE_FILE = Path(__file__).parent / "xueqiu_cookie.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

_CACHE = {}
_CACHE_TTL = {}


def _sess():
    if not COOKIE_FILE.exists():
        return None, "还没有雪球 cookie（xueqiu_cookie.json）"
    try:
        ck = json.loads(COOKIE_FILE.read_text(encoding="utf-8-sig")).get("cookie") or {}
    except Exception as e:
        return None, f"cookie 文件读不了：{e}"
    if not ck.get("xq_a_token"):
        return None, "cookie 里没有 xq_a_token"

    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://xueqiu.com/",
        "Origin": "https://xueqiu.com",
    })
    for k, v in ck.items():
        s.cookies.set(k, v, domain=".xueqiu.com")
    return s, None


def _ok(status, j) -> bool:
    if status != 200:
        return False
    ec = j.get("error_code")
    return ec in (None, 0, "0")


def status() -> dict:
    """cookie 状态"""
    if not COOKIE_FILE.exists():
        return {"ok": True, "configured": False, "note": "还没有雪球 cookie"}
    try:
        d = json.loads(COOKIE_FILE.read_text(encoding="utf-8-sig"))
        ck = d.get("cookie") or {}
        # 解 xq_id_token 看过期时间
        exp_note = ""
        tok = ck.get("xq_id_token")
        if tok and tok.count(".") == 2:
            import base64
            p = tok.split(".")[1]
            p += "=" * (-len(p) % 4)
            try:
                info = json.loads(base64.urlsafe_b64decode(p))
                exp = info.get("exp", 0)
                days = (exp - time.time()) / 86400
                exp_note = (f"有效期至 {time.strftime('%Y-%m-%d', time.localtime(exp))}"
                            f"（还剩 {days:.0f} 天）")
                if days <= 3:
                    exp_note += " ⚠ 快过期了"
            except Exception:
                pass
        return {
            "ok": True, "configured": True,
            "saved_at": d.get("saved_at"),
            "uid": ck.get("u"),
            "has_token": bool(ck.get("xq_a_token")),
            "exp_note": exp_note,
            "cookie_count": len(ck),
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:100]}


# ══════════════════════════════════════════════════════════════
#  ① 批量报价
# ══════════════════════════════════════════════════════════════
def quote(codes: list) -> dict:
    """批量报价（雪球口径）"""
    s, err = _sess()
    if not s:
        return {"ok": False, "error": err}

    syms = []
    for c in codes:
        c = str(c).zfill(6)
        if c.startswith(("6", "5", "9")):
            syms.append("SH" + c)
        elif c.startswith(("8", "4", "92")):
            syms.append("BJ" + c)
        else:
            syms.append("SZ" + c)

    try:
        r = s.get("https://stock.xueqiu.com/v5/stock/batch/quote.json",
                  params={"symbol": ",".join(syms[:50]), "extend": "detail"}, timeout=15)
        j = r.json()
        if not _ok(r.status_code, j):
            return {"ok": False, "error": j.get("error_description") or "接口拒绝"}

        items = (j.get("data") or {}).get("items") or []
        rows = []
        for it in items:
            q = it.get("quote") or {}
            sym = str(q.get("symbol") or "")
            rows.append({
                "code": sym[2:] if len(sym) > 2 else sym,
                "name": q.get("name"),
                "price": q.get("current"),
                "pct": q.get("percent"),
                "open": q.get("open"),
                "high": q.get("high"),
                "low": q.get("low"),
                "prev_close": q.get("last_close"),
                "volume": q.get("volume"),
                "amount": q.get("amount"),
                "turnover": q.get("turnover_rate"),
                "pe": q.get("pe_ttm"),
                "pb": q.get("pb"),
                "market_status": (it.get("market") or {}).get("status_desc"),
            })
        return {"ok": True, "count": len(rows), "items": rows, "source": "xueqiu"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:90]}"}


# ══════════════════════════════════════════════════════════════
#  ② 日 K 线
# ══════════════════════════════════════════════════════════════
def kline(code: str, days: int = 250, ttl: int = 1800) -> dict:
    """日 K 线（前复权）"""
    code = str(code).zfill(6)
    key = f"kl_{code}_{days}"
    if key in _CACHE and time.time() - _CACHE_TTL.get(key, 0) < ttl:
        return _CACHE[key]

    s, err = _sess()
    if not s:
        return {"ok": False, "error": err}

    if code.startswith(("6", "5", "9")):
        sym = "SH" + code
    elif code.startswith(("8", "4", "92")):
        sym = "BJ" + code
    else:
        sym = "SZ" + code

    try:
        r = s.get("https://stock.xueqiu.com/v5/stock/chart/kline.json", params={
            "symbol": sym,
            "begin": int(time.time() * 1000),
            "period": "day",
            "type": "before",       # 前复权
            "count": -min(days, 1000),
            "indicator": "kline,ma,volume",
        }, timeout=20)
        j = r.json()
        if not _ok(r.status_code, j):
            return {"ok": False, "error": j.get("error_description") or "接口拒绝"}

        d = j.get("data") or {}
        cols = d.get("column") or []
        items = d.get("item") or []
        if not items:
            return {"ok": True, "available": False, "note": "没有 K 线数据"}

        idx = {c: i for i, c in enumerate(cols)}
        rows = []
        for it in items:
            def g(name, default=None):
                i = idx.get(name)
                return it[i] if i is not None and i < len(it) else default
            ts = g("timestamp")
            rows.append({
                "date": time.strftime("%Y-%m-%d", time.localtime(ts / 1000)) if ts else "",
                "open": g("open"), "high": g("high"), "low": g("low"),
                "close": g("close"), "volume": g("volume"),
                "amount": g("amount"), "pct": g("percent"),
                "turnover": g("turnoverrate"),
                "ma5": g("ma5"), "ma10": g("ma10"), "ma20": g("ma20"), "ma30": g("ma30"),
            })
        out = {"ok": True, "available": True, "code": code, "count": len(rows),
               "rows": rows, "source": "xueqiu"}
        _CACHE[key] = out
        _CACHE_TTL[key] = time.time()
        return out
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:90]}"}


# ══════════════════════════════════════════════════════════════
#  ③ 我的自选股
# ══════════════════════════════════════════════════════════════
def watchlist(ttl: int = 300) -> dict:
    """雪球自选股（可直接同步到工具）"""
    key = "watchlist"
    if key in _CACHE and time.time() - _CACHE_TTL.get(key, 0) < ttl:
        return _CACHE[key]

    s, err = _sess()
    if not s:
        return {"ok": False, "error": err}

    try:
        r = s.get("https://stock.xueqiu.com/v5/stock/portfolio/stock/list.json",
                  params={"pid": -1, "category": 1, "size": 100}, timeout=15)
        j = r.json()
        if not _ok(r.status_code, j):
            return {"ok": False, "error": j.get("error_description") or "接口拒绝"}

        stocks = (j.get("data") or {}).get("stocks") or []
        items = []
        for x in stocks:
            sym = str(x.get("symbol") or "")
            items.append({
                "code": sym[2:] if len(sym) > 2 else sym,
                "symbol": sym,
                "name": x.get("name"),
                "type": x.get("type"),        # 13=ETF 之类
                "exchange": x.get("exchange"),
            })
        out = {"ok": True, "count": len(items), "items": items,
               "note": f"雪球自选 {len(items)} 只（含 ETF）"}
        _CACHE[key] = out
        _CACHE_TTL[key] = time.time()
        return out
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:90]}"}


# ══════════════════════════════════════════════════════════════
#  ④ 雪球热门股
# ══════════════════════════════════════════════════════════════
def hot_stocks(ttl: int = 1800) -> dict:
    """雪球热度榜（情绪面）"""
    key = "hot"
    if key in _CACHE and time.time() - _CACHE_TTL.get(key, 0) < ttl:
        return _CACHE[key]

    s, err = _sess()
    if not s:
        return {"ok": False, "error": err}

    try:
        r = s.get("https://stock.xueqiu.com/v5/stock/hot_stock/list.json",
                  params={"size": 30, "type": 10, "_type": 10}, timeout=15)
        j = r.json()
        if not _ok(r.status_code, j):
            return {"ok": False, "error": j.get("error_description") or "接口拒绝"}

        items = (j.get("data") or {}).get("items") or []
        rows = []
        for i, x in enumerate(items):
            sym = str(x.get("code") or "")
            rows.append({
                "rank": i + 1,
                "symbol": sym,
                "code": sym[2:] if len(sym) > 2 else sym,
                "name": x.get("name"),
                "heat": x.get("value"),
                "pct": x.get("percent"),
            })
        out = {"ok": True, "count": len(rows), "items": rows,
               "note": "雪球热度榜 —— 越靠前散户关注越多（反向指标）"}
        _CACHE[key] = out
        _CACHE_TTL[key] = time.time()
        return out
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:90]}"}
